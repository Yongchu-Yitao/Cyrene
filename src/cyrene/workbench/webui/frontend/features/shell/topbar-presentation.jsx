export function readTopbarPortalTheme() {
    var portalTheme = {};
    var themeSource = document.querySelector(".workbench-shell");
    if (themeSource && typeof getComputedStyle === "function") {
      var computedTheme = getComputedStyle(themeSource);
      [
        "--wb-surface", "--wb-card-bg", "--wb-card-bg-strong", "--wb-line", "--wb-line-2",
        "--wb-text", "--wb-muted", "--wb-faint",
        "--wb-control-bg", "--wb-control-hover-bg", "--wb-row-hover-bg",
        "--wb-flyout-bg", "--wb-flyout-border", "--wb-flyout-radius", "--wb-flyout-shadow",
        "--wb-green", "--wb-amber", "--wb-red", "--wb-accent", "--wb-ui-font-scale",
      ].forEach(function (name) { portalTheme[name] = computedTheme.getPropertyValue(name); });
      portalTheme.fontFamily = computedTheme.fontFamily;
    }
    return portalTheme;
  }

export function readTopbarMenuTop(rect) {
  var topbar = typeof document !== "undefined" ? document.querySelector(".workbench-topbar") : null;
  if (topbar && typeof topbar.getBoundingClientRect === "function") {
    var bottom = Math.round(topbar.getBoundingClientRect().bottom);
    if (bottom > 0) return bottom;
  }
  return rect ? Math.round(rect.bottom + 8) : 58;
}

export function readCenteredAnchorMenuVars(anchorEl, menuWidth) {
  if (!anchorEl || typeof anchorEl.getBoundingClientRect !== "function" || typeof window === "undefined") return undefined;
  var rect = anchorEl.getBoundingClientRect();
  if (!rect || rect.width <= 0) return undefined;
  var width = menuWidth || 286;
  var centerX = rect.left + rect.width / 2;
  var viewportLeft = Math.max(8, Math.min(centerX - width / 2, window.innerWidth - width - 8));
  var originX = Math.max(24, Math.min(width - 24, Math.round(centerX - viewportLeft)));
  return {
    "--wb-project-menu-left": Math.round(viewportLeft - (rect.left + 1)) + "px",
    "--wb-project-menu-origin-x": originX + "px",
  };
}

export function topbarCandidates(recentSessions, overflowSessions, sessionCandidates, activeTabKey, activePage, activeChatId) {
  var fallbackTabs = (Array.isArray(recentSessions) ? recentSessions : []).concat(
    Array.isArray(overflowSessions) ? overflowSessions : []
  );
  var candidates = Array.isArray(sessionCandidates) && sessionCandidates.length
    ? sessionCandidates : fallbackTabs;
  var selectedTabKey = String(activeTabKey || (activePage === "chat" && activeChatId ? "chat:" + activeChatId : ""));
  return { candidates, selectedTabKey };
}
