// Semantic category icon badges for Cyrene Tutorial Center.
var GUIDE_VISUALS = {
  overview: { icon: "compass", cat: "overview" },
  "project-basics": { icon: "folder", cat: "overview" },
  "cyrene-assistant": { icon: "sparkle", cat: "chat" },
  "chat-basics": { icon: "chat", cat: "chat" },
  "chat-deep": { icon: "columns", cat: "chat" },
  "knowledge-basics": { icon: "book", cat: "knowledge" },
  "memory-basics": { icon: "bulb", cat: "memory" },
  "schedule-basics": { icon: "calendar", cat: "schedule" },
  search: { icon: "search", cat: "extensions" },
  "plugins-hooks": { icon: "plug", cat: "extensions" },
  shortcuts: { icon: "keyboard", cat: "extensions" },
  "settings-overview": { icon: "settings", cat: "settings" },
  "browser-live": { icon: "globe", cat: "settings" },
  "remote-control": { icon: "devices", cat: "settings" },
  "profile-tray": { icon: "pulse", cat: "settings" },
};

var TOUR_ICONS = {
  compass: [
    React.createElement("circle", { key: "a", cx: "12", cy: "12", r: "9" }),
    React.createElement("polygon", { key: "b", points: "16.24 7.76 14.12 14.12 7.76 16.24 9.88 9.88 16.24 7.76" }),
  ],
  folder: [
    React.createElement("path", { key: "a", d: "M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z" }),
  ],
  sparkle: [
    React.createElement("path", { key: "a", d: "M12 3 14.4 9.6 21 12l-6.6 2.4L12 21l-2.4-6.6L3 12l6.6-2.4Z" }),
  ],
  chat: [
    React.createElement("path", { key: "a", d: "M21 15a4 4 0 0 1-4 4H8l-5 3V7a4 4 0 0 1 4-4h10a4 4 0 0 1 4 4Z" }),
    React.createElement("path", { key: "b", d: "M8 9h8M8 13h5" }),
  ],
  columns: [
    React.createElement("rect", { key: "a", x: "3", y: "4", width: "18", height: "16", rx: "2.5" }),
    React.createElement("path", { key: "b", d: "M12 4v16" }),
  ],
  book: [
    React.createElement("path", { key: "a", d: "M4 19.5v-15A2.5 2.5 0 0 1 6.5 2H19a1 1 0 0 1 1 1v18a1 1 0 0 1-1 1H6.5a1 1 0 0 1 0-5H20" }),
  ],
  bulb: [
    React.createElement("path", { key: "a", d: "M12 3a6 6 0 0 0-6 6c0 2.4 1.4 4.4 3.5 5.4V17a1 1 0 0 0 1 1h3a1 1 0 0 0 1-1v-2.6C16.6 13.4 18 11.4 18 9a6 6 0 0 0-6-6Z" }),
    React.createElement("path", { key: "b", d: "M9.5 21h5" }),
  ],
  calendar: [
    React.createElement("rect", { key: "a", x: "3", y: "4", width: "18", height: "18", rx: "2" }),
    React.createElement("path", { key: "b", d: "M16 2v4M8 2v4M3 10h18" }),
  ],
  search: [
    React.createElement("circle", { key: "a", cx: "11", cy: "11", r: "7" }),
    React.createElement("path", { key: "b", d: "m20 20-3.5-3.5" }),
  ],
  plug: [
    React.createElement("rect", { key: "a", x: "3", y: "3", width: "7", height: "7", rx: "1.5" }),
    React.createElement("rect", { key: "b", x: "14", y: "3", width: "7", height: "7", rx: "1.5" }),
    React.createElement("rect", { key: "c", x: "14", y: "14", width: "7", height: "7", rx: "1.5" }),
    React.createElement("rect", { key: "d", x: "3", y: "14", width: "7", height: "7", rx: "1.5" }),
  ],
  keyboard: [
    React.createElement("rect", { key: "a", x: "2", y: "5", width: "20", height: "14", rx: "2.5" }),
    React.createElement("path", { key: "b", d: "M6 9h.01M10 9h.01M14 9h.01M18 9h.01M7 15h10" }),
  ],
  settings: [
    React.createElement("circle", { key: "a", cx: "12", cy: "12", r: "3" }),
    React.createElement("path", { key: "b", d: "M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" }),
  ],
  globe: [
    React.createElement("circle", { key: "a", cx: "12", cy: "12", r: "9" }),
    React.createElement("path", { key: "b", d: "M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18" }),
  ],
  devices: [
    React.createElement("rect", { key: "a", x: "2", y: "4", width: "14", height: "11", rx: "2" }),
    React.createElement("path", { key: "b", d: "M6 19h6" }),
    React.createElement("rect", { key: "c", x: "16", y: "9", width: "6", height: "11", rx: "1.5" }),
  ],
  pulse: [
    React.createElement("path", { key: "a", d: "M3 12h4l3-7 4 14 3-7h4" }),
  ],
  check: [
    React.createElement("path", { key: "a", d: "m5 13 4 4L19 7" }),
  ],
  play: [
    React.createElement("polygon", { key: "a", points: "7 5 19 12 7 19 7 5" }),
  ],
  close: [
    React.createElement("path", { key: "a", d: "M18 6 6 18M6 6l12 12" }),
  ],
  chevron: [
    React.createElement("path", { key: "a", d: "m9 18 6-6-6-6" }),
  ],
};

function guideVisual(guideId, moduleId) {
  return GUIDE_VISUALS[guideId] || { icon: "compass", cat: moduleId || "overview" };
}

function TourIcon({ name, size }) {
  var px = size || 15;
  return React.createElement(
    "svg",
    {
      width: px,
      height: px,
      viewBox: "0 0 24 24",
      fill: "none",
      stroke: "currentColor",
      strokeWidth: "1.85",
      strokeLinecap: "round",
      strokeLinejoin: "round",
      "aria-hidden": "true",
    },
    TOUR_ICONS[name] || TOUR_ICONS.compass
  );
}

export { guideVisual, TourIcon }
