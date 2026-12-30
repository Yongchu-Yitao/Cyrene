import { readPortalTheme, readTopbarBottom } from "../../shared/overlay/anchored-popover.jsx"

export function readTopbarPortalTheme() {
  return readPortalTheme();
}

export function readTopbarMenuTop(rect) {
  return readTopbarBottom(rect);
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
