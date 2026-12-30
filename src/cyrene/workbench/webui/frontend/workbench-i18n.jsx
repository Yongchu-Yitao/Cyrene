import { WORKBENCH_TOOL_NAME_ALIASES } from "./shared/i18n/tool-name-aliases.jsx"

var __inlineExt = typeof EXTENSION_TRANSLATIONS !== "undefined" ? EXTENSION_TRANSLATIONS : null;
var __inlineEn = typeof WORKBENCH_TRANSLATIONS_EN !== "undefined" ? WORKBENCH_TRANSLATIONS_EN : null;
var __inlineZh = typeof WORKBENCH_TRANSLATIONS_ZH !== "undefined" ? WORKBENCH_TRANSLATIONS_ZH : null;

// Workbench-only i18n, independent from global renderer state.
var WORKBENCH_TRANSLATIONS = {
  en: Object.assign({}, __inlineExt && __inlineExt.en, __inlineEn),
  zh: Object.assign({}, __inlineExt && __inlineExt.zh, __inlineZh),
};
var __workbenchLoadedLocales = {
  en: Boolean(__inlineEn),
  zh: Boolean(__inlineZh),
};
var __workbenchLocalePromises = { en: null, zh: null };
var __workbenchExtensionPromise = null;

function ensureExtensionTranslations() {
  if (__inlineExt) return Promise.resolve(__inlineExt);
  if (!__workbenchExtensionPromise) {
    __workbenchExtensionPromise = import("./shared/i18n/extension-translations.jsx").then(function (mod) {
      __inlineExt = mod.EXTENSION_TRANSLATIONS;
      return __inlineExt;
    });
  }
  return __workbenchExtensionPromise;
}

function loadWorkbenchLocaleCatalog(lang) {
  var target = lang === "zh" ? "zh" : "en";
  if (__workbenchLoadedLocales[target]) return Promise.resolve();
  if (__workbenchLocalePromises[target]) return __workbenchLocalePromises[target];
  var loadCore = target === "zh"
    ? import("./shared/i18n/catalog-zh.jsx").then(function (m) { return m.WORKBENCH_TRANSLATIONS_ZH; })
    : import("./shared/i18n/catalog-en.jsx").then(function (m) { return m.WORKBENCH_TRANSLATIONS_EN; });
  __workbenchLocalePromises[target] = Promise.all([ensureExtensionTranslations(), loadCore]).then(function (parts) {
    var ext = parts[0] && parts[0][target] || {};
    var core = parts[1] || {};
    var custom = Object.assign({}, WORKBENCH_TRANSLATIONS[target]);
    Object.assign(WORKBENCH_TRANSLATIONS[target], ext, core, custom);
    __workbenchLoadedLocales[target] = true;
    workbenchI18nVersion += 1;
    __workbenchI18nSubscribers.forEach(function (fn) { fn(workbenchI18nVersion); });
  }).catch(function () {
    __workbenchLocalePromises[target] = null;
  });
  return __workbenchLocalePromises[target];
}

var workbenchI18nLang = "en";
var workbenchI18nVersion = 0;
var __workbenchI18nSubscribers = new Set();
var __workbenchMissingTranslationKeys = new Set();
var __workbenchExpectedDesktopLanguage = "";

function workbenchUsableTranslation(value) {
  return typeof value === "string" && value.trim().length > 0;
}

function reportWorkbenchMissingTranslation(key, lang, fallbackUsed) {
  var marker = lang + ":" + key;
  if (__workbenchMissingTranslationKeys.has(marker)) return;
  __workbenchMissingTranslationKeys.add(marker);
  try {
    window.dispatchEvent(new CustomEvent("cyrene:i18n-missing", {
      detail: { key: String(key), lang: lang, fallbackUsed: fallbackUsed === true },
    }));
  } catch (e) {}
}

function workbenchInterpolate(text, params) {
  if (!params) return text;
  var pluralValue = params.count !== undefined ? Number(params.count) : Number(params.n);
  text = text.replace(/\{\{([^{}|]*)\|([^{}]*)\}\}/g, function (_match, singular, plural) {
    return pluralValue === 1 ? singular : plural;
  });
  Object.keys(params).forEach(function (name) {
    text = text.split("{" + name + "}").join(String(params[name]));
  });
  return text;
}

var __workbenchNormalizedToolKeyCache = { en: null, zh: null };

function normalizeWorkbenchToolKey(name) {
  return String(name || "")
    .trim()
    .replace(/\.r[23]$/, "")
    .replace(/[\s.\-]+/g, "_")
    .replace(/([a-z0-9])([A-Z])/g, "$1_$2")
    .replace(/([A-Z])([A-Z][a-z])/g, "$1_$2")
    .replace(/_+/g, "_")
    .replace(/^_+|_+$/g, "")
    .toLowerCase();
}

function getNormalizedWorkbenchToolKeyIndex(lang, dict) {
  var version = typeof workbenchI18nVersion === "number" ? workbenchI18nVersion : 0;
  var cached = __workbenchNormalizedToolKeyCache[lang];
  if (cached && cached.dict === dict && cached.version === version) return cached.map;
  var map = Object.create(null);
  Object.keys(dict || {}).forEach(function (entryKey) {
    if (entryKey.indexOf("toolName.") !== 0) return;
    var norm = normalizeWorkbenchToolKey(entryKey.slice("toolName.".length));
    if (norm && !map[norm]) map[norm] = entryKey;
  });
  Object.keys(WORKBENCH_TOOL_NAME_ALIASES || {}).forEach(function (aliasFrom) {
    var targetKey = "toolName." + WORKBENCH_TOOL_NAME_ALIASES[aliasFrom];
    if (!dict || dict[targetKey] === undefined) return;
    var norm = normalizeWorkbenchToolKey(aliasFrom);
    if (norm && !map[norm]) map[norm] = targetKey;
  });
  __workbenchNormalizedToolKeyCache[lang] = { dict: dict, version: version, map: map };
  return map;
}

function resolveNormalizedWorkbenchToolKey(toolName, lang, dict) {
  var norm = normalizeWorkbenchToolKey(toolName);
  if (!norm) return "";
  var map = getNormalizedWorkbenchToolKeyIndex(lang, dict);
  if (map[norm]) return map[norm];
  if (norm.indexOf("toolbox_") === 0) {
    var delegatedNorm = norm.slice("toolbox_".length);
    if (map[delegatedNorm]) return map[delegatedNorm];
  }
  return "";
}

function resolveWorkbenchToolKey(key, lang, dict) {
  var originalToolName = String(key).slice("toolName.".length);
  var toolName = originalToolName;
  toolName = toolName.replace(/\.r[23]$/, "");
  var alias = WORKBENCH_TOOL_NAME_ALIASES[toolName];
  var resolvedKey = alias ? "toolName." + alias : (toolName !== originalToolName ? "toolName." + toolName : key);
  if (dict[resolvedKey] !== undefined) return resolvedKey;
  // Durable traces name deferred discovery calls as `toolbox.<operation>`.
  // Resolve the operation through the same built-in alias catalog so both
  // valid calls and rejected historical calls keep raw protocol IDs out of
  // the user-facing activity timeline.
  if (toolName.indexOf("toolbox.") === 0) {
    var delegatedName = toolName.slice("toolbox.".length);
    var delegatedKey = "toolName." + (WORKBENCH_TOOL_NAME_ALIASES[delegatedName] || delegatedName);
    if (dict[delegatedKey] !== undefined) return delegatedKey;
  }
  // Usage stats normalize tool IDs to snake_case (e.g. `card.update` ->
  // `card_update`, `Glob` -> `glob`), so fall back to normalized matching.
  return resolveNormalizedWorkbenchToolKey(toolName, lang, dict) || resolvedKey;
}

function workbenchTranslateForLang(key, lang, params, fallback) {
  lang = lang === "zh" ? "zh" : "en";
  var dict = WORKBENCH_TRANSLATIONS[lang] || WORKBENCH_TRANSLATIONS.en;
  var text = dict[key];
  var resolvedKey = key;
  var isToolKey = String(key).indexOf("toolName.") === 0;
  if (text === undefined && isToolKey) {
    resolvedKey = resolveWorkbenchToolKey(key, lang, dict);
    text = dict[resolvedKey];
  }
  var localeMissing = !workbenchUsableTranslation(text);
  if (localeMissing) {
    var enDict = WORKBENCH_TRANSLATIONS.en || {};
    text = enDict[resolvedKey];
    if (text === undefined && isToolKey) {
      text = enDict[resolveWorkbenchToolKey(key, "en", enDict)];
    }
  }
  if (!workbenchUsableTranslation(text)) {
    text = fallback !== undefined ? fallback : key;
  }
  if (localeMissing) reportWorkbenchMissingTranslation(key, lang, text !== key);
  return workbenchInterpolate(text, params);
}

function workbenchT(key, params, fallback) {
  // Most Workbench components historically call t(key, fallback), while
  // parameterized strings call t(key, params, fallback). Accept both forms so
  // unknown dynamic keys fall back to their raw user-facing value instead of
  // leaking prefixes such as `toolName.` or `memory.learning.toolParam.`.
  if (typeof params === "string" && fallback === undefined) {
    fallback = params;
    params = null;
  }
  return workbenchTranslateForLang(
    key,
    workbenchI18nLang || "en",
    params,
    fallback
  );
}

function workbenchLocale(lang) {
  return (lang || workbenchI18nLang) === "zh" ? "zh-CN" : "en-US";
}

var __dateFormatterCache = new Map();
var __numberFormatterCache = new Map();

function cachedIntlFormatter(cache, Ctor, locale, options) {
  var key = null;
  try {
    key = locale + ":" + (options ? JSON.stringify(options) : "");
  } catch (e) {
    return new Ctor(locale, options || {});
  }
  var existing = cache.get(key);
  if (existing) return existing;
  var formatter = new Ctor(locale, options || {});
  if (cache.size >= 64) cache.clear();
  cache.set(key, formatter);
  return formatter;
}

function workbenchFormatDate(value, options) {
  if (value === undefined || value === null || value === "") return "";
  try {
    var date = value instanceof Date ? value : new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    return cachedIntlFormatter(__dateFormatterCache, Intl.DateTimeFormat, workbenchLocale(), options).format(date);
  } catch (e) {
    return String(value);
  }
}

function workbenchFormatNumber(value, options) {
  var number = Number(value);
  if (!Number.isFinite(number)) return String(value == null ? "" : value);
  try { return cachedIntlFormatter(__numberFormatterCache, Intl.NumberFormat, workbenchLocale(), options).format(number); }
  catch (e) { return String(number); }
}

function workbenchToolName(toolName, lang) {
  var raw = String(toolName || "").trim();
  if (!raw) return lang === "zh" ? "工具" : "Tool";
  // Permission events use risk-qualified operation IDs while tool-name
  // translations are keyed by the stable capability ID.
  raw = raw.replace(/\.r[23]$/, "");
  return workbenchTranslateForLang(
    "toolName." + raw,
    lang || workbenchI18nLang || "en",
    null,
    raw
  );
}

function workbenchCleanPermissionText(value) {
  return String(value || "")
    .replace(/^(?:⚠️|⚠|📂|💡|🔐|🔒|🛡️|🛡)\s*/gm, "")
    .replace(/`{3,}[^\n`]*\n([\s\S]*?)\n`{3,}/g, "$1")
    .trim();
}

function workbenchJoinScopeHint(scopeHint, operationName) {
  var scope = String(scopeHint || "").trim();
  if (!scope) return operationName;
  return (/[A-Za-z0-9]$/.test(scope) && /^[A-Za-z0-9]/.test(operationName))
    ? scope + " " + operationName
    : scope + operationName;
}

function workbenchPermissionQuestionText(pending, lang) {
  var question = pending && typeof pending === "object" ? pending : {};
  var meta = question.meta && typeof question.meta === "object" ? { ...question.meta } : {};
  var rawText = workbenchCleanPermissionText(question.text);
  var operationId = String(meta.operation || meta.tool_name || "").trim();
  var toolId = String(meta.tool_name || operationId).trim();
  if (!operationId && !toolId) {
    return rawText;
  }
  var resolvedLang = lang || workbenchI18nLang || "en";
  var operationName = workbenchJoinScopeHint(meta.scope_hint, workbenchToolName(operationId, resolvedLang));
  var localizedToolName = workbenchToolName(toolId, resolvedLang);
  var lines = [
    workbenchTranslateForLang(
      "workbenchChat.permissionRequest",
      resolvedLang,
      { operation: operationName },
      "Agent requests authorization for {operation}."
    ),
    workbenchTranslateForLang(
      "workbenchChat.permissionTool",
      resolvedLang,
      { tool: localizedToolName },
      "Tool: {tool}"
    ),
  ];
  var target = String(meta.path_hint || "").trim();
  if (target && !/^cyrene-(?:setting|lifecycle):/.test(target)) {
    lines.push(workbenchTranslateForLang(
      "workbenchChat.permissionTarget",
      resolvedLang,
      { target: target },
      "Target: {target}"
    ));
  }
  var reason = String(meta.reason || "").trim();
  if (reason) {
    lines.push(workbenchTranslateForLang(
      "workbenchChat.permissionReason",
      resolvedLang,
      { reason: reason },
      "Reason: {reason}"
    ));
  }
  lines.push(workbenchTranslateForLang(
    "workbenchChat.permissionPrompt",
    resolvedLang,
    null,
    "Allow this operation?"
  ));
  return lines.join("\n");
}

function persistWorkbenchRuntimeLanguage(lang, requireSave) {
  try {
    return fetch("/api/settings/namespaces/runtime", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ changes: { app_language: lang } }),
    }).then(function (response) {
      if (requireSave && !response.ok) throw new Error(workbenchT("settings.error") + " (HTTP " + response.status + ")");
    }).catch(function (error) { if (requireSave) throw error; });
  } catch (error) {
    return requireSave ? Promise.reject(error) : Promise.resolve();
  }
}

function syncWorkbenchDesktopLanguage(lang, requireSave) {
  try {
    if (!window.cyrene || typeof window.cyrene.updateDesktopSettings !== "function") return Promise.resolve();
    var read = typeof window.cyrene.getDesktopSettings === "function"
      ? window.cyrene.getDesktopSettings()
      : Promise.resolve(null);
    return Promise.resolve(read).then(function (settings) {
      if (settings && settings.language === lang) return;
      __workbenchExpectedDesktopLanguage = lang;
      return window.cyrene.updateDesktopSettings({ language: lang }).catch(function (error) {
        if (__workbenchExpectedDesktopLanguage === lang) __workbenchExpectedDesktopLanguage = "";
        throw error;
      });
    }).catch(function (error) { if (requireSave) throw error; });
  } catch (error) {
    return requireSave ? Promise.reject(error) : Promise.resolve();
  }
}

function applyWorkbenchLang(lang, options) {
  if (lang !== "en" && lang !== "zh") return;
  options = options || {};
  var changed = workbenchI18nLang !== lang;
  workbenchI18nLang = lang;
  loadWorkbenchLocaleCatalog(lang);
  var saved;
  if (options.persist !== false) {
    try { localStorage.setItem("cyrene-workbench-lang", lang); } catch (e) {}
    saved = Promise.all([
      syncWorkbenchDesktopLanguage(lang, options.requireSave),
      persistWorkbenchRuntimeLanguage(lang, options.requireSave),
    ]);
  }
  if (changed || options.force === true) {
    workbenchI18nVersion += 1;
    __workbenchI18nSubscribers.forEach(function (fn) { fn(workbenchI18nVersion); });
  }
  document.documentElement.dataset.workbenchLang = lang;
  document.documentElement.lang = lang === "zh" ? "zh-CN" : "en";
  if (changed || options.force === true) {
    try {
      window.dispatchEvent(new CustomEvent("cyrene:i18n-changed", { detail: { lang: lang } }));
    } catch (e) {}
  }
  return saved;
}

function setWorkbenchLang(lang, options) {
  return applyWorkbenchLang(lang, { persist: true, requireSave: options?.requireSave === true });
}

function useWorkbenchI18n() {
  var vState = React.useState(workbenchI18nVersion);
  var setV = vState[1];
  React.useEffect(function () {
    __workbenchI18nSubscribers.add(setV);
    return function () { __workbenchI18nSubscribers.delete(setV); };
  }, []);
  return {
    t: workbenchT,
    lang: workbenchI18nLang || "en",
    setLang: setWorkbenchLang,
    formatDate: workbenchFormatDate,
    formatNumber: workbenchFormatNumber,
  };
}

(function initWorkbenchLang() {
  var stored = "";
  try { stored = localStorage.getItem("cyrene-workbench-lang"); } catch (e) {}
  if (stored !== "en" && stored !== "zh") {
    try { stored = localStorage.getItem("cyrene-lang"); } catch (e2) {}
  }
  if (stored === "en" || stored === "zh") {
    workbenchI18nLang = stored;
  } else {
    var nav = (navigator.language || "").toLowerCase();
    workbenchI18nLang = nav.indexOf("zh") === 0 ? "zh" : "en";
  }
  document.documentElement.dataset.workbenchLang = workbenchI18nLang;
  document.documentElement.lang = workbenchI18nLang === "zh" ? "zh-CN" : "en";
  loadWorkbenchLocaleCatalog(workbenchI18nLang);
})();

function registerWorkbenchTranslations(translations) {
  var changed = false;
  ["en", "zh"].forEach(function (lang) {
    if (translations && translations[lang]) {
      Object.assign(WORKBENCH_TRANSLATIONS[lang], translations[lang]);
      changed = true;
    }
  });
  if (changed) {
    workbenchI18nVersion += 1;
    __workbenchI18nSubscribers.forEach(function (fn) { fn(workbenchI18nVersion); });
  }
}

try {
  window.addEventListener("storage", function (event) {
    if (!event || event.key !== "cyrene-workbench-lang") return;
    if (event.newValue === "en" || event.newValue === "zh") {
      applyWorkbenchLang(event.newValue, { persist: false });
    }
  });
} catch (e) {}

try {
  if (window.cyrene && typeof window.cyrene.onDesktopLanguageChanged === "function") {
    window.cyrene.onDesktopLanguageChanged(function (lang) {
      if (lang !== "en" && lang !== "zh") return;
      var expected = __workbenchExpectedDesktopLanguage === lang;
      if (expected) __workbenchExpectedDesktopLanguage = "";
      try { localStorage.setItem("cyrene-workbench-lang", lang); } catch (e) {}
      applyWorkbenchLang(lang, { persist: false });
      if (!expected) persistWorkbenchRuntimeLanguage(lang);
    });
  }
} catch (e) {}

try {
  var workbenchEvents = window.CyreneUI && window.CyreneUI.has("events")
    ? window.CyreneUI.require("events")
    : null;
  if (workbenchEvents && typeof workbenchEvents.subscribe === "function") {
    workbenchEvents.subscribe(function (event) {
      if (!event || event.type !== "settings_changed" || event.namespace !== "runtime") return;
      if (Array.isArray(event.changed) && event.changed.indexOf("app_language") < 0) return;
      syncWorkbenchLangFromRuntime();
    });
  }
} catch (e) {}

function syncWorkbenchLangFromRuntime() {
  try {
    return fetch("/api/settings/namespaces/runtime").then(function (response) {
      return response.ok ? response.json() : null;
    }).then(function (payload) {
      var lang = payload && payload.values && payload.values.app_language;
      if (lang !== "en" && lang !== "zh") return;
      try { localStorage.setItem("cyrene-workbench-lang", lang); } catch (e) {}
      applyWorkbenchLang(lang, { persist: false });
      syncWorkbenchDesktopLanguage(lang);
    }).catch(function () {});
  } catch (e) {
    return Promise.resolve();
  }
}

syncWorkbenchLangFromRuntime();

window.CyreneUI.i18n = window.CyreneUI.register("i18n", {
  translations: WORKBENCH_TRANSLATIONS,
  toolNameAliases: WORKBENCH_TOOL_NAME_ALIASES,
  t: workbenchT,
  tForLang: workbenchTranslateForLang,
  toolName: workbenchToolName,
  permissionQuestionText: workbenchPermissionQuestionText,
  setLang: setWorkbenchLang,
  getLang: function () { return workbenchI18nLang || "en"; },
  getVersion: function () { return workbenchI18nVersion; },
  getLocale: workbenchLocale,
  formatDate: workbenchFormatDate,
  formatNumber: workbenchFormatNumber,
  getMissingKeys: function () { return Array.from(__workbenchMissingTranslationKeys); },
  isCatalogReady: function () { return Boolean(__workbenchLoadedLocales[workbenchI18nLang || "en"]); },
  use: useWorkbenchI18n,
  registerTranslations: registerWorkbenchTranslations,
});

export { useWorkbenchI18n }
