// Single source of truth for Workbench appearance, plugin themes, resolved CSS
// tokens, and live theme synchronization across shell & plugin iframes.

import { pickReadableTextColor } from "../shared/theme/contrast.mjs"
import { resolvePackAssetUrl } from "../shared/icons/icon-registry.jsx"
import { workbenchServices } from "../shared/runtime/services.jsx"

var TOKEN_STYLE_ID = "cyrene-plugin-theme-vars";
var SHEET_LINK_ID = "cyrene-plugin-theme-sheet";

var RESOLVED_TOKEN_KEYS = [
  "--bg", "--bg-1", "--bg-2", "--bg-3", "--line", "--line-2",
  "--text", "--text-2", "--text-3",
  "--accent", "--accent-faint", "--accent-dim", "--accent-text",
  "--warn", "--err", "--info",
  "--wb-surface", "--wb-card-bg", "--wb-text", "--wb-muted", "--wb-line", "--wb-accent",
  "--r-sm", "--r-md", "--r-lg", "--mono", "--sans",
];

function readThemeTweak(key, fallback) {
  try {
    var value = localStorage.getItem("cyrene-tweak-" + key);
    return value !== null ? JSON.parse(value) : fallback;
  } catch (error) {
    return fallback;
  }
}

function writeThemeTweak(key, value) {
  try {
    if (value === null || value === undefined || value === "") {
      localStorage.removeItem("cyrene-tweak-" + key);
    } else {
      localStorage.setItem("cyrene-tweak-" + key, JSON.stringify(value));
    }
  } catch (error) {}
}

function applyAccentTokens(accent) {
  if (typeof document === "undefined") return;
  var rootStyle = document.documentElement.style;
  var value = typeof accent === "string" ? accent.trim() : "";
  var match = value.match(/^#([0-9a-f]{6})$/i);
  if (!match) {
    ["--accent", "--accent-faint", "--accent-dim", "--accent-text"].forEach(function (k) {
      rootStyle.removeProperty(k);
    });
    return;
  }
  var red = parseInt(match[1].slice(0, 2), 16);
  var green = parseInt(match[1].slice(2, 4), 16);
  var blue = parseInt(match[1].slice(4, 6), 16);
  rootStyle.setProperty("--accent", value);
  rootStyle.setProperty("--accent-faint", "rgba(" + red + "," + green + "," + blue + ",0.08)");
  rootStyle.setProperty("--accent-dim", "rgba(" + red + "," + green + "," + blue + ",0.35)");
  rootStyle.setProperty("--accent-text", pickReadableTextColor({ r: red, g: green, b: blue }));
}

function applyBackgroundTokens(lightBg, darkBg) {
  if (typeof document === "undefined") return;
  var rootStyle = document.documentElement.style;
  [["--wb-user-bg-light", lightBg], ["--wb-user-bg-dark", darkBg]].forEach(function (entry) {
    var value = typeof entry[1] === "string" ? entry[1].trim() : "";
    if (/^#[0-9a-f]{6}$/i.test(value)) rootStyle.setProperty(entry[0], value);
    else rootStyle.removeProperty(entry[0]);
  });
}

function pickModeMap(bag, mode) {
  if (!bag || typeof bag !== "object") return {};
  var alt = mode === "light" ? "dark" : "light";
  return bag[mode] || bag[alt] || {};
}

function buildFontFaceRules(theme) {
  var fonts = Array.isArray(theme && theme.fonts) ? theme.fonts : [];
  return fonts.map(function (font) {
    var url = resolvePackAssetUrl(theme.pack_id, font.asset);
    if (!url || !font.family) return "";
    var fam = String(font.family).replace(/["\\]/g, "");
    return '@font-face{font-family:"' + fam + '";src:url("' + url + '");font-weight:' + (font.weight || "400") + ";font-style:" + (font.style || "normal") + ";font-display:swap;}";
  }).filter(Boolean).join("\n");
}

function buildBackgroundOverlayRule(packId, bgCfg) {
  if (!bgCfg || !bgCfg.asset) return "";
  var bgUrl = resolvePackAssetUrl(packId, bgCfg.asset);
  if (!bgUrl) return "";
  var opacity = bgCfg.opacity != null ? Number(bgCfg.opacity) : 0.22;
  var blur = bgCfg.blur_px != null ? Number(bgCfg.blur_px) : 0;
  var filterCss = blur > 0 ? "filter:blur(" + blur + "px);" : "";
  return '.workbench-shell::before{content:"";position:fixed;inset:0;pointer-events:none;z-index:0;background:url("' + bgUrl + '") center/cover no-repeat;opacity:' + opacity + ";" + filterCss + "}";
}

function buildThemeCss(theme, actualTheme) {
  if (!theme) return "";
  var mode = actualTheme === "light" ? "light" : "dark";
  var merged = Object.assign({}, pickModeMap(theme.tokens, mode), pickModeMap(theme.code_theme, mode));
  var bgCfg = theme.background ? theme.background[mode] : null;
  var rules = [];
  var fontsCss = buildFontFaceRules(theme);
  if (fontsCss) rules.push(fontsCss);
  var decls = Object.keys(merged).map(function (name) { return name + ":" + merged[name] + ";"; });
  if (bgCfg && bgCfg.color) {
    decls.push((mode === "light" ? "--wb-user-bg-light" : "--wb-user-bg-dark") + ":" + bgCfg.color + ";");
  }
  if (decls.length) rules.push(":root{" + decls.join("") + "}");
  var bgRule = buildBackgroundOverlayRule(theme.pack_id, bgCfg);
  if (bgRule) rules.push(bgRule);
  return rules.join("\n");
}

function syncThemeDom(theme, actualTheme) {
  if (typeof document === "undefined") return;
  var styleEl = document.getElementById(TOKEN_STYLE_ID);
  var linkEl = document.getElementById(SHEET_LINK_ID);
  if (!theme) {
    if (styleEl) styleEl.remove();
    if (linkEl) linkEl.remove();
    delete document.documentElement.dataset.pluginTheme;
    return;
  }
  document.documentElement.dataset.pluginTheme = String(theme.id || "");
  var css = buildThemeCss(theme, actualTheme);
  if (css) {
    if (!styleEl) {
      styleEl = document.createElement("style");
      styleEl.id = TOKEN_STYLE_ID;
      document.head.appendChild(styleEl);
    }
    styleEl.textContent = css;
  } else if (styleEl) {
    styleEl.remove();
  }
  var sheetUrl = theme.stylesheet ? resolvePackAssetUrl(theme.pack_id, theme.stylesheet) : "";
  if (sheetUrl) {
    if (!linkEl) {
      linkEl = document.createElement("link");
      linkEl.id = SHEET_LINK_ID;
      linkEl.rel = "stylesheet";
      document.head.appendChild(linkEl);
    }
    if (linkEl.getAttribute("href") !== sheetUrl) linkEl.setAttribute("href", sheetUrl);
  } else if (linkEl) {
    linkEl.remove();
  }
}

function readResolvedTokens() {
  var tokens = {};
  if (typeof document === "undefined" || typeof getComputedStyle !== "function") return tokens;
  var computed = getComputedStyle(document.documentElement);
  RESOLVED_TOKEN_KEYS.forEach(function (name) {
    var val = computed.getPropertyValue(name);
    if (val) tokens[name] = val.trim();
  });
  return tokens;
}

function persistPluginThemeId(nextId, retry) {
  return fetch("/api/settings/namespaces/appearance").then(function (r) {
    return r.ok ? r.json() : Promise.reject(new Error("appearance unavailable"));
  }).then(function (payload) {
    return fetch("/api/settings/namespaces/appearance", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        changes: { plugin_theme_id: nextId },
        expected_revision: payload.revision,
      }),
    });
  }).then(function (res) {
    if (res.ok) return res;
    if (res.status === 409 && !retry) return persistPluginThemeId(nextId, true);
    throw new Error("theme save failed");
  }).catch(function () {});
}

function fetchServerPluginThemeId() {
  return fetch("/api/settings/namespaces/appearance").then(function (r) {
    return r.ok ? r.json() : null;
  }).then(function (payload) {
    return payload && payload.values ? String(payload.values.plugin_theme_id || "") : null;
  }).catch(function () { return null; });
}

function readPluginThemesList() {
  try {
    var snap = workbenchServices.plugins().snapshot();
    return Array.isArray(snap && snap.workbenchThemes) ? snap.workbenchThemes : [];
  } catch (error) {
    return [];
  }
}

function createThemeService() {
  var listeners = [];
  var activeId = String(readThemeTweak("pluginThemeId", "") || "");
  var started = false;

  function currentActual() {
    return typeof document !== "undefined" && document.documentElement.dataset.theme === "light" ? "light" : "dark";
  }
  function resolveActive() {
    if (!activeId) return null;
    return readPluginThemesList().find(function (item) { return String(item && item.id || "") === activeId; }) || null;
  }
  function getSnapshot() {
    return {
      actualTheme: currentActual(),
      pluginThemeId: activeId,
      pluginTheme: resolveActive(),
      themes: readPluginThemesList(),
      tokens: readResolvedTokens(),
    };
  }
  function reapply() {
    syncThemeDom(resolveActive(), currentActual());
    var snap = getSnapshot();
    listeners.slice().forEach(function (fn) { try { fn(snap); } catch (error) {} });
  }
  function syncFromServer() {
    fetchServerPluginThemeId().then(function (serverId) {
      if (serverId === null || serverId === activeId) return;
      activeId = serverId;
      writeThemeTweak("pluginThemeId", serverId);
      reapply();
    });
  }
  function start() {
    if (started || typeof document === "undefined") return;
    started = true;
    reapply();
    syncFromServer();
    try { workbenchServices.plugins().subscribe(reapply); } catch (error) {}
    try {
      workbenchServices.events().subscribe(function (ev) {
        if (ev && ev.type === "settings_changed" && ev.namespace === "appearance") syncFromServer();
      });
    } catch (error) {}
    if (typeof MutationObserver !== "undefined") {
      new MutationObserver(reapply).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    }
  }
  function setPluginThemeId(nextId, options) {
    activeId = String(nextId || "").trim();
    writeThemeTweak("pluginThemeId", activeId);
    reapply();
    if (!options || options.persist !== false) persistPluginThemeId(activeId, false);
  }
  function subscribe(listener) {
    if (typeof listener !== "function") return function () {};
    start();
    listeners.push(listener);
    return function () { listeners = listeners.filter(function (fn) { return fn !== listener; }); };
  }
  return {
    start: start,
    sync: function () { start(); reapply(); },
    reapply: reapply,
    getSnapshot: getSnapshot,
    listPluginThemes: readPluginThemesList,
    setPluginThemeId: setPluginThemeId,
    readResolvedTokens: readResolvedTokens,
    readTweak: readThemeTweak,
    writeTweak: writeThemeTweak,
    applyAccent: applyAccentTokens,
    applyBackgrounds: applyBackgroundTokens,
    subscribe: subscribe,
  };
}

var ThemeService = createThemeService();

if (typeof window !== "undefined" && window.CyreneUI) {
  window.CyreneUI.theme = window.CyreneUI.register("theme", ThemeService);
}

export {
  ThemeService,
  applyAccentTokens,
  applyBackgroundTokens,
  buildThemeCss,
  readResolvedTokens,
  readThemeTweak,
  writeThemeTweak,
}
