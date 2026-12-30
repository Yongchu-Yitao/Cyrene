// Unified Workbench icon registry for built-in surfaces, notifications,
// settings pages, menus, topbar islands, and plugin pack image assets.

var { useEffect: useIconEffect, useState: useIconState } = React;

var ICON_ALIASES = {
  desktop: "monitor",
  devices: "monitor",
  sigma: "chart",
  usage: "chart",
  "bar-chart": "chart",
  browser: "globe",
  tool: "wrench",
  plugin: "plug",
  meter: "gauge",
  pulse: "activity",
  bolt: "zap",
  weather: "sun",
  notification: "bell",
  notifications: "bell",
  warning: "alert-triangle",
  error: "alert-circle",
  puzzle: "plug",
};

var ICON_SHAPES = {
  monitor: [["rect", { x: 2, y: 3, width: 20, height: 14, rx: 2 }], ["path", { d: "M8 21h8M12 17v4" }]],
  terminal: [["rect", { x: 3, y: 4, width: 18, height: 16, rx: 3 }], ["path", { d: "m7.5 9.5 3 2.5-3 2.5M13 14.5h3.5" }]],
  code: [["path", { d: "m8 9-4 3 4 3M16 9l4 3-4 3M13.5 6l-3 12" }]],
  cpu: [["rect", { x: 6, y: 6, width: 12, height: 12, rx: 2 }], ["path", { d: "M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4" }]],
  database: [["ellipse", { cx: 12, cy: 5, rx: 8, ry: 3 }], ["path", { d: "M4 5v14c0 1.66 3.58 3 8 3s8-1.34 8-3V5M4 12c0 1.66 3.58 3 8 3s8-1.34 8-3" }]],
  server: [["rect", { x: 3, y: 3, width: 18, height: 7, rx: 2 }], ["rect", { x: 3, y: 14, width: 18, height: 7, rx: 2 }], ["path", { d: "M7 6.5h.01M7 17.5h.01" }]],
  git: [["circle", { cx: 6, cy: 6, r: 2.5 }], ["circle", { cx: 18, cy: 6, r: 2.5 }], ["circle", { cx: 6, cy: 18, r: 2.5 }], ["path", { d: "M6 8.5v7M18 8.5a6 6 0 0 1-6 6H6" }]],
  bug: [["rect", { x: 8, y: 8, width: 8, height: 11, rx: 4 }], ["path", { d: "M9 8V6a3 3 0 0 1 6 0v2M4 11h4M16 11h4M4 16h4M16 16h4M5 6l3 2M19 6l-3 2" }]],
  wrench: [["path", { d: "M14.7 6.3a4 4 0 0 0 5.3 5.3l-9.7 9.7a2 2 0 0 1-2.8 0l-.8-.8a2 2 0 0 1 0-2.8l9.7-9.7" }]],
  plug: [["path", { d: "M9 3v5M15 3v5M6 8h12v3a6 6 0 0 1-12 0V8ZM12 17v4" }]],
  chart: [["path", { d: "M4 19h16M7 16v-5M12 16V7M17 16v-8" }]],
  gauge: [["path", { d: "M4 16a8 8 0 1 1 16 0M12 14l4-4" }], ["circle", { cx: 12, cy: 14, r: 1.5 }]],
  activity: [["path", { d: "M3 12h4l2.5-6 4 12 2.5-6H21" }]],
  zap: [["path", { d: "M13 2 4 14h7l-1 8 9-12h-7l1-8Z" }]],
  flame: [["path", { d: "M12 3c2.5 3 6 5.5 6 10a6 6 0 1 1-12 0c0-2.8 1.5-5.3 3.5-7 .2 1.8 1.2 3 2.5 3.5C11.5 7 11.7 5 12 3Z" }]],
  clock: [["circle", { cx: 12, cy: 12, r: 9 }], ["path", { d: "M12 7v5l3 2" }]],
  timer: [["path", { d: "M10 2h4M12 14l3-3" }], ["circle", { cx: 12, cy: 14, r: 7 }]],
  battery: [["rect", { x: 2, y: 7, width: 17, height: 10, rx: 2 }], ["path", { d: "M22 10v4M6 11v2M10 11v2" }]],
  coins: [["circle", { cx: 9, cy: 9, r: 6 }], ["path", { d: "M15 9a6 6 0 1 1-6 6" }]],
  wallet: [["rect", { x: 3, y: 5, width: 18, height: 14, rx: 2.5 }], ["path", { d: "M16 12h5M3 9h18" }]],
  globe: [["circle", { cx: 12, cy: 12, r: 9 }], ["path", { d: "M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18" }]],
  cloud: [["path", { d: "M7 18h10a4 4 0 0 0 .8-7.9A5.5 5.5 0 0 0 7.2 8.7 4.5 4.5 0 0 0 7 18Z" }]],
  wifi: [["path", { d: "M5 10a10 10 0 0 1 14 0M8 13.5a5.5 5.5 0 0 1 8 0M12 17.5h.01" }]],
  download: [["path", { d: "M12 3v12m0 0-4-4m4 4 4-4M4 19h16" }]],
  upload: [["path", { d: "M12 15V3m0 0-4 4m4-4 4 4M4 19h16" }]],
  link: [["path", { d: "M10 14a4 4 0 0 1 0-5.7l2.5-2.5a4 4 0 0 1 5.7 5.7l-1.3 1.3M14 10a4 4 0 0 1 0 5.7l-2.5 2.5a4 4 0 0 1-5.7-5.7l1.3-1.3" }]],
  sun: [["circle", { cx: 12, cy: 12, r: 4 }], ["path", { d: "M12 2v2.5M12 19.5V22M4.9 4.9l1.8 1.8M17.3 17.3l1.8 1.8M2 12h2.5M19.5 12H22M4.9 19.1l1.8-1.8M17.3 6.7l1.8-1.8" }]],
  "cloud-sun": [["path", { d: "M12 3v2M5.5 5.5l1.4 1.4M3 11h2M8.5 10a3.5 3.5 0 0 1 6.4-1.5M9 19h8.5a3.5 3.5 0 0 0 .6-6.9A4.5 4.5 0 0 0 9.4 11 3.5 3.5 0 0 0 9 19Z" }]],
  bell: [["path", { d: "M6 9a6 6 0 1 1 12 0c0 5 2 6.5 2 6.5H4s2-1.5 2-6.5M10 19a2 2 0 0 0 4 0" }]],
  mail: [["rect", { x: 3, y: 5, width: 18, height: 14, rx: 2 }], ["path", { d: "m4 7 8 6 8-6" }]],
  calendar: [["rect", { x: 3, y: 5, width: 18, height: 16, rx: 2 }], ["path", { d: "M8 3v4M16 3v4M3 10h18" }]],
  file: [["path", { d: "M6 3h8l4 4v14H6Z" }], ["path", { d: "M14 3v4h4" }]],
  folder: [["path", { d: "M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z" }]],
  music: [["path", { d: "M9 18V6l11-2v12" }], ["circle", { cx: 6.5, cy: 18, r: 2.5 }], ["circle", { cx: 17.5, cy: 16, r: 2.5 }]],
  shield: [["path", { d: "M12 3 5 6v6c0 4.5 3 7.5 7 9 4-1.5 7-4.5 7-9V6l-7-3Z" }]],
  key: [["circle", { cx: 8, cy: 14, r: 4 }], ["path", { d: "m11 11 8-8M17 5l2 2M14.5 7.5l2 2" }]],
  sparkles: [["path", { d: "M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M18.4 5.6l-2.1 2.1M7.7 16.3l-2.1 2.1" }]],
  palette: [["circle", { cx: 12, cy: 12, r: 9 }], ["circle", { cx: 9, cy: 10, r: 1 }], ["circle", { cx: 15, cy: 10, r: 1 }], ["circle", { cx: 12, cy: 7.5, r: 1 }]],
  settings: [["circle", { cx: 12, cy: 12, r: 3 }], ["path", { d: "M12 2v3M12 19v3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M2 12h3M19 12h3M4.9 19.1 7 17M17 7l2.1-2.1" }]],
  "alert-triangle": [["path", { d: "M10.3 4.3 2.5 18a1.8 1.8 0 0 0 1.6 2.7h15.8A1.8 1.8 0 0 0 21.5 18L13.7 4.3a1.9 1.9 0 0 0-3.4 0Z" }], ["path", { d: "M12 9.5v4M12 17v.01" }]],
  "alert-circle": [["circle", { cx: 12, cy: 12, r: 9 }], ["path", { d: "M12 8v4.5M12 16.5v.01" }]],
  info: [["circle", { cx: 12, cy: 12, r: 9 }], ["path", { d: "M12 11v5M12 7.5v.01" }]],
  check: [["path", { d: "m5 13 4 4L19 7" }]],
  x: [["path", { d: "m6 6 12 12M18 6 6 18" }]],
  "external-link": [["path", { d: "M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5" }]],
  "at-sign": [["circle", { cx: 12, cy: 12, r: 4 }], ["path", { d: "M16 12v1a2.5 2.5 0 0 0 5 0v-1a9 9 0 1 0-3 6.7" }]],
};

var WORKBENCH_ICON_NAMES = Object.freeze(Object.keys(ICON_SHAPES));

function resolvePackAssetUrl(packId, rawAsset) {
  var asset = String(rawAsset || "").trim().replace(/\\/g, "/");
  var pid = String(packId || "").trim();
  if (!asset || !pid || asset.charAt(0) === "/") return "";
  var parts = asset.split("/").filter(Boolean);
  if (!parts.length || parts.some(function (seg) { return seg === ".." || seg.charAt(0) === "."; })) return "";
  return "/api/plugins/packs/" + encodeURIComponent(pid) + "/assets/" + parts.map(encodeURIComponent).join("/");
}

function renderNamedIcon(name, size, className) {
  var key = String(name || "").trim().toLowerCase();
  var canonical = ICON_ALIASES[key] || key;
  var shapes = ICON_SHAPES[canonical];
  if (!shapes) return null;
  var dim = Number(size) || 14;
  return (
    <svg className={className} viewBox="0 0 24 24" width={dim} height={dim} fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {shapes.map(function (shape, idx) {
        return React.createElement(shape[0], Object.assign({ key: idx }, shape[1]));
      })}
    </svg>
  );
}

function PackAssetImg({ src, size, className, fallback }) {
  var [failed, setFailed] = useIconState(false);
  useIconEffect(function () { setFailed(false); }, [src]);
  if (failed) return fallback;
  var dim = Number(size) || 14;
  var explicitSize = Boolean(className) || dim !== 14;
  return (
    <img
      className={className || "workbench-plugin-glyph-img"}
      src={src}
      width={explicitSize ? dim : undefined}
      height={explicitSize ? dim : undefined}
      alt=""
      draggable="false"
      onError={function () { setFailed(true); }}
    />
  );
}

function WorkbenchIcon({ name, asset, text, packId, size, className, fallback }) {
  var dim = Number(size) || 14;
  var fallbackNode = renderNamedIcon(name, dim, className)
    || (text ? <span className="workbench-plugin-island-glyph-text">{String(text).slice(0, 2)}</span> : null)
    || renderNamedIcon(fallback || "sparkles", dim, className);
  var assetUrl = resolvePackAssetUrl(packId, asset);
  return assetUrl ? <PackAssetImg src={assetUrl} size={dim} className={className} fallback={fallbackNode} /> : fallbackNode;
}

export {
  WORKBENCH_ICON_NAMES,
  WorkbenchIcon,
  renderNamedIcon,
  resolvePackAssetUrl,
}
