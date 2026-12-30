import { workbenchServices } from "../runtime/services.jsx"
import {
  SEARCH_TYPES,
  SEARCH_TYPE_ORDER,
  SEARCH_GROUP_KEYS,
  SearchIcon,
  getPluginSearchMeta,
  getQuickActionEntries,
  getIdleCommandEntries,
  matchCommands,
  matchSettings,
  buildRecentEntries,
  highlightSnippet,
  formatResultMeta,
  renderQuickActionTile,
  renderRecentRow,
  renderIdleCommandRow,
  renderStandardResultRow,
  renderArchiveResultRow,
  renderSkeletonRows,
} from "./presenters.jsx"

// Cyrene — global Workbench search & command overlay
const { useState: useStateSr, useEffect: useEffectSr, useRef: useRefSr, useMemo: useMemoSr } = React;
var SEARCH_REQUEST_TIMEOUT_MS = 10000;

function flattenSearchGroups(groups, typeOrder) {
  var out = [];
  typeOrder.forEach(function (type) {
    var arr = groups[type];
    if (Array.isArray(arr)) arr.forEach(function (item) { out.push(item); });
  });
  return out;
}

function navigateSearchEntry(entry, callbacks) {
  if (!entry) return;
  if (entry.kind === "command") {
    if (callbacks.onCommand) callbacks.onCommand(entry.id);
    if (callbacks.onClose) callbacks.onClose();
    return;
  }
  if (entry.kind === "setting") {
    if (callbacks.onOpenSettings) callbacks.onOpenSettings(entry.tab, entry.id || null);
    if (callbacks.onClose) callbacks.onClose();
    return;
  }
  try {
    var contrib = workbenchServices.pluginContributions();
    if (contrib && contrib.openSearchResult(entry)) {
      if (callbacks.onClose) callbacks.onClose();
      return;
    }
  } catch (error) {}
  workbenchServices.navigation().navigate({
    type: entry.type || "conversation",
    id: entry.id,
    projectId: entry.projectId,
    sessionId: entry.sessionId,
    chatId: entry.chatId,
    docId: entry.docId,
    memId: entry.memId,
    taskId: entry.taskId,
    entityId: entry.entityId,
  });
  if (callbacks.onClose) callbacks.onClose();
}

function clearAbortController(abortRef) {
  if (!abortRef.current) return;
  if (abortRef.current.__cyreneTimeoutId) clearTimeout(abortRef.current.__cyreneTimeoutId);
  try { abortRef.current.abort(); } catch (e) {}
  abortRef.current = null;
}

function buildSearchUrl(q, activeType, archiveMode) {
  if (archiveMode) return "/api/search/conversations?q=" + encodeURIComponent(q) + "&limit=50";
  var typesParam = activeType === "all" ? "" : activeType;
  return "/api/workbench/search?q=" + encodeURIComponent(q) + "&types=" + encodeURIComponent(typesParam) + "&limit=50";
}

function shouldIgnoreSearchResponse(controller, requestId, requestSeqRef, setStatus) {
  if (requestSeqRef.current !== requestId) return true;
  if (!controller.signal.aborted) return false;
  if (controller.__cyreneTimedOut) setStatus("error");
  return true;
}

function deliverSearchPayload(data, params) {
  if (params.archiveMode) {
    params.onArchiveDone(data.ok && Array.isArray(data.results) ? data.results : []);
    return;
  }
  params.onWorkbenchDone(data.ok && data.groups ? data.groups : {});
}

async function runSearchFetch(q, controller, requestId, requestSeqRef, abortRef, params) {
  try {
    var response = await fetch(buildSearchUrl(q, params.activeType, params.archiveMode), { signal: controller.signal });
    if (shouldIgnoreSearchResponse(controller, requestId, requestSeqRef, params.setStatus)) return;
    if (!response.ok) throw new Error("HTTP " + response.status);
    var data = await response.json();
    if (shouldIgnoreSearchResponse(controller, requestId, requestSeqRef, params.setStatus)) return;
    deliverSearchPayload(data, params);
  } catch (e) {
    if (requestSeqRef.current !== requestId) return;
    if (e && e.name === "AbortError" && !controller.__cyreneTimedOut) return;
    console.error("Search failed:", e);
    params.setStatus("error");
  } finally {
    if (controller.__cyreneTimeoutId) clearTimeout(controller.__cyreneTimeoutId);
    if (abortRef.current === controller) abortRef.current = null;
  }
}

function useSearchQueryEffect(params) {
  var debounceRef = useRefSr(null);
  var abortRef = useRefSr(null);
  var requestSeqRef = useRefSr(0);

  useEffectSr(function () {
    var requestId = ++requestSeqRef.current;
    if (debounceRef.current) clearTimeout(debounceRef.current);
    clearAbortController(abortRef);
    var q = params.query.trim();
    if (!q) {
      params.onReset();
      return undefined;
    }
    params.onLoading();
    debounceRef.current = setTimeout(function () {
      var controller = new AbortController();
      controller.__cyreneTimedOut = false;
      controller.__cyreneTimeoutId = setTimeout(function () {
        if (requestSeqRef.current !== requestId || controller.signal.aborted) return;
        controller.__cyreneTimedOut = true;
        controller.abort();
      }, SEARCH_REQUEST_TIMEOUT_MS);
      abortRef.current = controller;
      runSearchFetch(q, controller, requestId, requestSeqRef, abortRef, params);
    }, 220);

    return function () {
      if (requestSeqRef.current === requestId) requestSeqRef.current += 1;
      if (debounceRef.current) clearTimeout(debounceRef.current);
      clearAbortController(abortRef);
    };
  }, [params.query, params.activeType, params.archiveMode, params.moduleKey]);
}

function useSearchKeyboard(opts) {
  useEffectSr(function () {
    function scrollRow(idx) {
      if (!opts.resultsRef.current) return;
      var node = opts.resultsRef.current.querySelector('[data-search-index="' + idx + '"]');
      if (node && typeof node.scrollIntoView === "function") node.scrollIntoView({ block: "nearest" });
    }
    function onKeyDown(e) {
      if (e.key === "Escape") { e.preventDefault(); if (opts.onClose) opts.onClose(); return; }
      if (e.key === "Tab" && !opts.archiveMode && opts.searchTypes.length > 1) {
        e.preventDefault();
        var cur = opts.searchTypes.findIndex(function (item) { return item.id === opts.activeType; });
        var next = (cur + (e.shiftKey ? -1 : 1) + opts.searchTypes.length) % opts.searchTypes.length;
        opts.onSelectType(opts.searchTypes[next].id);
        return;
      }
      var list = opts.flatListRef.current;
      if (!list.length) return;
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        var delta = e.key === "ArrowDown" ? 1 : -1;
        opts.setSelectedIndex(function (prev) {
          var nextIdx = (prev + delta + list.length) % list.length;
          scrollRow(nextIdx);
          return nextIdx;
        });
        return;
      }
      if (e.key === "Enter" && (opts.status === "idle" || opts.status === "done")) {
        var picked = list[opts.selectedIndex];
        if (picked) { e.preventDefault(); opts.onActivate(picked); }
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return function () { window.removeEventListener("keydown", onKeyDown); };
  }, [opts.onClose, opts.archiveMode, opts.activeType, opts.searchTypes.length, opts.status, opts.selectedIndex]);
}

function SearchOverlayHeader({ inputRef, query, placeholder, status, archiveMode, onChange, onClear, onClose, t }) {
  var iconName = status === "loading" ? "spinner" : (archiveMode ? "archive" : "search");
  var iconClass = "search-icon" + (status === "loading" ? " is-spinning" : "") + (archiveMode ? " is-accent" : "");
  return React.createElement("div", { className: "search-overlay-header" },
    React.createElement("span", { className: iconClass },
      React.createElement(SearchIcon, { name: iconName, size: 16 })
    ),
    React.createElement("input", {
      ref: inputRef,
      type: "text",
      value: query,
      onChange: function (e) { onChange(e.target.value); },
      placeholder: placeholder,
      "aria-label": placeholder,
    }),
    query && React.createElement("button", {
      type: "button",
      className: "search-clear-btn",
      onClick: onClear,
      title: t("search.clear"),
      "aria-label": t("search.clear"),
    }, React.createElement(SearchIcon, { name: "close", size: 14 })),
    React.createElement("button", {
      type: "button",
      className: "search-overlay-close",
      onClick: onClose,
      title: t("search.close"),
    }, t("search.closeShortcut"))
  );
}

function SearchOverlayFilters({ searchTypes, activeType, archiveMode, onSelectType, onToggleArchive, t }) {
  if (archiveMode) {
    return React.createElement("div", { className: "search-overlay-filters archive" },
      React.createElement("button", {
        type: "button",
        className: "search-archive-toggle active",
        onClick: function () { onToggleArchive(false); },
      },
        React.createElement(SearchIcon, { name: "back", size: 14 }),
        React.createElement("span", null, t("search.backToWorkbench"))
      ),
      React.createElement("span", { className: "search-filter-note" }, t("search.archiveToggleHint"))
    );
  }
  return React.createElement("div", {
    className: "search-overlay-filters",
    role: "tablist",
    "aria-label": t("search.filterLabel"),
  },
    React.createElement("div", { className: "search-filter-chips" },
      searchTypes.map(function (item) {
        return React.createElement("button", {
          type: "button",
          role: "tab",
          "aria-selected": activeType === item.id,
          key: item.id,
          className: "search-type-chip" + (activeType === item.id ? " active" : ""),
          onClick: function () { onSelectType(item.id); },
        }, item.title || t(item.labelKey));
      })
    ),
    React.createElement("button", {
      type: "button",
      className: "search-archive-toggle",
      onClick: function () { onToggleArchive(true); },
      title: t("search.archiveToggleHint"),
    },
      React.createElement(SearchIcon, { name: "archive", size: 14 }),
      React.createElement("span", null, t("search.archiveToggle"))
    )
  );
}

function SearchIdleContent({ quickActions, recentItems, idleCommands, selectedIndex, handlers, t }) {
  var idx = 0;
  return React.createElement("div", { className: "search-idle-content" },
    React.createElement("div", { className: "search-empty-actions", role: "group", "aria-label": t("search.newButton") },
      quickActions.map(function (cmd) {
        return renderQuickActionTile(cmd, idx++, selectedIndex, handlers.onHover, handlers.onActivate, handlers.onKeyDown);
      })
    ),
    recentItems.length > 0 && React.createElement("div", { className: "search-result-group", role: "group", "aria-label": t("search.recentGroup") },
      React.createElement("div", { className: "search-result-group-header" },
        React.createElement("span", null, t("search.recentGroup")),
        React.createElement("span", { className: "search-group-count" }, recentItems.length)
      ),
      recentItems.map(function (item) {
        return renderRecentRow(item, idx++, selectedIndex, handlers.onHover, handlers.onActivate, handlers.onKeyDown);
      })
    ),
    idleCommands.length > 0 && React.createElement("div", { className: "search-result-group", role: "group", "aria-label": t("search.quickCommandsGroup") },
      React.createElement("div", { className: "search-result-group-header" },
        React.createElement("span", null, t("search.quickCommandsGroup")),
        React.createElement("span", { className: "search-group-count" }, t("search.quickCommandsHint"))
      ),
      React.createElement("div", { className: "search-idle-cmd-grid" },
        idleCommands.map(function (cmd) {
          return renderIdleCommandRow(cmd, idx++, selectedIndex, handlers.onHover, handlers.onActivate, handlers.onKeyDown);
        })
      )
    )
  );
}

function SearchResultsContent({ paletteCommands, paletteSettings, groups, results, searchTypeOrder, archiveMode, query, selectedIndex, handlers, t }) {
  var idx = 0;
  var blocks = [];
  if (paletteCommands.length) {
    blocks.push(React.createElement("div", { className: "search-result-group", role: "group", "aria-label": t("search.commandGroup"), key: "g_cmd" },
      React.createElement("div", { className: "search-result-group-header" },
        React.createElement("span", null, t("search.commandGroup")),
        React.createElement("span", { className: "search-group-count" }, paletteCommands.length)
      ),
      paletteCommands.map(function (cmd) {
        return renderStandardResultRow({
          key: "cmd_" + cmd.id, idx: idx++, selectedIndex: selectedIndex, extraClass: "search-result-command",
          cat: cmd.cat, icon: cmd.icon, titleNode: highlightSnippet(cmd.label, query),
          snippetNode: cmd.hint || null, shortcut: cmd.shortcut,
          ariaLabel: cmd.label + (cmd.hint ? ", " + cmd.hint : ""), entry: cmd,
          onHover: handlers.onHover, onActivate: handlers.onActivate, onKeyDown: handlers.onKeyDown,
        });
      })
    ));
  }
  if (paletteSettings.length) {
    blocks.push(React.createElement("div", { className: "search-result-group", role: "group", "aria-label": t("search.settingsGroup"), key: "g_set" },
      React.createElement("div", { className: "search-result-group-header" },
        React.createElement("span", null, t("search.settingsGroup")),
        React.createElement("span", { className: "search-group-count" }, paletteSettings.length)
      ),
      paletteSettings.map(function (item) {
        return renderStandardResultRow({
          key: "set_" + (item.id || "tab_" + item.tab), idx: idx++, selectedIndex: selectedIndex, extraClass: "search-result-setting",
          cat: "setting", icon: "settings", titleNode: highlightSnippet(item.label, query),
          meta: item.tabLabel ? t("search.settingsGroup") + " · " + item.tabLabel : "",
          snippetNode: item.hint || null, ariaLabel: item.label + ", " + t("search.settingsGroup"), entry: item,
          onHover: handlers.onHover, onActivate: handlers.onActivate, onKeyDown: handlers.onKeyDown,
        });
      })
    ));
  }
  if (archiveMode && results.length) {
    blocks.push(React.createElement("div", { className: "search-result-group", role: "group", "aria-label": t("search.group.conversations"), key: "g_arch" },
      React.createElement("div", { className: "search-result-group-header" },
        React.createElement("span", null, t("search.group.conversations")),
        React.createElement("span", { className: "search-group-count" }, results.length)
      ),
      results.map(function (item) {
        return renderArchiveResultRow(item, idx++, query, selectedIndex, handlers, t);
      })
    ));
  } else if (!archiveMode) {
    searchTypeOrder.forEach(function (type) {
      var arr = groups[type];
      if (!Array.isArray(arr) || !arr.length) return;
      blocks.push(React.createElement("div", { className: "search-result-group", role: "group", "aria-label": t(SEARCH_GROUP_KEYS[type], {}, type), key: "g_" + type },
        React.createElement("div", { className: "search-result-group-header" },
          React.createElement("span", null, t(SEARCH_GROUP_KEYS[type], {}, type)),
          React.createElement("span", { className: "search-group-count" }, arr.length)
        ),
        arr.map(function (item, i) {
          var title = item.titleKey ? t(item.titleKey) : (item.title || "—");
          return renderStandardResultRow({
            key: type + "_" + (item.id || i) + "_" + i, idx: idx++, selectedIndex: selectedIndex,
            cat: item.type || type, icon: item.type || type, titleNode: highlightSnippet(title, query),
            meta: formatResultMeta(item, t), snippetNode: item.snippet ? highlightSnippet(item.snippet, query) : null,
            ariaLabel: title + ", " + (item.snippet || ""), entry: item,
            onHover: handlers.onHover, onActivate: handlers.onActivate, onKeyDown: handlers.onKeyDown,
          });
        })
      ));
    });
  }
  return React.createElement(React.Fragment, null, blocks);
}

function SearchOverlayBody({
  resultsRef, status, archiveMode, isIdleWorkbench, hasNoResults,
  quickActions, recentItems, idleCommands, paletteCommands, paletteSettings,
  groups, results, searchTypeOrder, query, selectedIndex, handlers,
  onTryArchive, onResetSearch, t,
}) {
  return React.createElement("div", {
    className: "search-overlay-body", ref: resultsRef,
    "aria-label": t("search.resultsLabel"), "aria-live": "polite", "aria-atomic": "false",
  },
    status === "loading" && renderSkeletonRows(),
    isIdleWorkbench && React.createElement(SearchIdleContent, {
      quickActions: quickActions, recentItems: recentItems, idleCommands: idleCommands,
      selectedIndex: selectedIndex, handlers: handlers, t: t,
    }),
    status === "idle" && archiveMode && React.createElement("div", { className: "search-empty-state" },
      React.createElement("span", { className: "search-badge-icon is-archive", "aria-hidden": "true" },
        React.createElement(SearchIcon, { name: "archive", size: 16 })
      ),
      React.createElement("span", null, t("search.emptyStateArchive"))
    ),
    hasNoResults && React.createElement("div", { className: "search-no-results" },
      React.createElement("div", { className: "search-no-results-title" }, archiveMode ? t("search.noResultsArchive") : t("search.noResults")),
      React.createElement("div", { className: "search-no-results-actions" },
        !archiveMode && React.createElement("button", {
          type: "button", className: "search-type-chip active", onClick: onTryArchive,
        }, t("search.tryArchive")),
        React.createElement("button", {
          type: "button", className: "search-type-chip search-soft-chip", onClick: onResetSearch,
        }, t("search.clear"))
      )
    ),
    status === "error" && React.createElement("div", { className: "search-error-state" }, t("search.error")),
    status === "done" && !hasNoResults && React.createElement(SearchResultsContent, {
      paletteCommands: paletteCommands, paletteSettings: paletteSettings, groups: groups,
      results: results, searchTypeOrder: searchTypeOrder, archiveMode: archiveMode,
      query: query, selectedIndex: selectedIndex, handlers: handlers, t: t,
    })
  );
}

function SearchOverlayFooter({ archiveMode, status, totalCount, t }) {
  var rightText = status === "loading"
    ? t("search.loading")
    : (status === "done" ? t("search.resultsCount", { n: totalCount }) : (archiveMode ? t("search.emptyStateArchive") : t("search.footerHint")));
  return React.createElement("div", { className: "search-overlay-footer" },
    React.createElement("div", { className: "search-footer-keys" },
      React.createElement("span", { className: "search-key-hint" },
        React.createElement("kbd", { className: "search-kbd" }, "↑"),
        React.createElement("kbd", { className: "search-kbd" }, "↓"),
        React.createElement("span", null, t("search.key.navigate"))
      ),
      React.createElement("span", { className: "search-key-hint" },
        React.createElement("kbd", { className: "search-kbd" }, "↵"),
        React.createElement("span", null, t("search.key.open"))
      ),
      !archiveMode && React.createElement("span", { className: "search-key-hint" },
        React.createElement("kbd", { className: "search-kbd" }, "Tab"),
        React.createElement("span", null, t("search.key.scope"))
      ),
      React.createElement("span", { className: "search-key-hint" },
        React.createElement("kbd", { className: "search-kbd" }, "Esc"),
        React.createElement("span", null, t("search.key.close"))
      )
    ),
    React.createElement("span", { className: "search-footer-status" }, rightText)
  );
}

function SearchOverlay({ onClose, onCommand, onOpenSettings, projects, recentChatsByProject }) {
  var { t } = workbenchServices.i18n().use();
  var dataStore = workbenchServices.data();
  dataStore.useVersion();
  var pluginModules = Array.isArray(dataStore.state.pluginModules) ? dataStore.state.pluginModules : [];
  var isEnabled = function (id) { return ["knowledge", "memory", "schedule"].indexOf(id) < 0 || pluginModules.indexOf(id) >= 0; };
  var pluginSearch = getPluginSearchMeta();
  var searchTypes = SEARCH_TYPES.filter(function (item) { return isEnabled(item.id); }).concat(pluginSearch.extraTypes);
  var searchTypeOrder = SEARCH_TYPE_ORDER.filter(isEnabled).concat(pluginSearch.extraOrder);

  var inputRef = useRefSr(null);
  var resultsRef = useRefSr(null);
  var flatListRef = useRefSr([]);
  var [query, setQuery] = useStateSr("");
  var [activeType, setActiveType] = useStateSr("all");
  var [archiveMode, setArchiveMode] = useStateSr(false);
  var [results, setResults] = useStateSr([]);
  var [groups, setGroups] = useStateSr({});
  var [status, setStatus] = useStateSr("idle");
  var [selectedIndex, setSelectedIndex] = useStateSr(0);

  useEffectSr(function () {
    if (activeType !== "all" && !isEnabled(activeType)) setActiveType("all");
  }, [pluginModules.join("|"), activeType]);

  useEffectSr(function () {
    var prevActive = document.activeElement;
    if (inputRef.current) inputRef.current.focus();
    return function () { if (prevActive && typeof prevActive.focus === "function") prevActive.focus(); };
  }, []);

  useSearchQueryEffect({
    query: query, activeType: activeType, archiveMode: archiveMode, moduleKey: pluginModules.join("|"),
    onReset: function () { setResults([]); setGroups({}); setStatus("idle"); setSelectedIndex(0); },
    onLoading: function () { setStatus("loading"); setSelectedIndex(0); },
    onArchiveDone: function (list) { setResults(list); setGroups({}); setStatus("done"); setSelectedIndex(0); },
    onWorkbenchDone: function (nextGroups) {
      setGroups(nextGroups);
      setResults(flattenSearchGroups(nextGroups, searchTypeOrder));
      setStatus("done");
      setSelectedIndex(0);
    },
    setStatus: setStatus,
  });

  var idleBundles = useMemoSr(function () {
    return {
      quickActions: getQuickActionEntries(t),
      idleCommands: getIdleCommandEntries(t),
      recentItems: buildRecentEntries(projects, recentChatsByProject, t),
    };
  }, [projects, recentChatsByProject, t]);

  var showPalette = !archiveMode && activeType === "all";
  var paletteCommands = showPalette ? matchCommands(query, t) : [];
  var paletteSettings = showPalette ? matchSettings(query, pluginModules, t) : [];
  var isIdleWorkbench = status === "idle" && !archiveMode;
  var flatList = isIdleWorkbench
    ? idleBundles.quickActions.concat(idleBundles.recentItems).concat(idleBundles.idleCommands)
    : paletteCommands.concat(paletteSettings).concat(archiveMode ? results : flattenSearchGroups(groups, searchTypeOrder));
  flatListRef.current = flatList;

  function activateEntry(entry) {
    navigateSearchEntry(entry, { onClose: onClose, onCommand: onCommand, onOpenSettings: onOpenSettings });
  }

  useSearchKeyboard({
    resultsRef: resultsRef, flatListRef: flatListRef, onClose: onClose,
    archiveMode: archiveMode, activeType: activeType, searchTypes: searchTypes,
    status: status, selectedIndex: selectedIndex, setSelectedIndex: setSelectedIndex,
    onSelectType: function (id) { setActiveType(id); setSelectedIndex(0); },
    onActivate: activateEntry,
  });

  var handlers = {
    onHover: function (idx) { setSelectedIndex(idx); },
    onActivate: activateEntry,
    onKeyDown: function (e, entry) {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); e.stopPropagation(); activateEntry(entry); }
    },
  };

  var totalCount = flatList.length;
  var placeholder = archiveMode ? t("search.placeholderArchive") : t("search.placeholder");

  return React.createElement("div", {
    className: "search-overlay",
    onClick: function (e) { if (e.target === e.currentTarget && onClose) onClose(); },
  },
    React.createElement("div", {
      className: "search-overlay-panel", role: "dialog", "aria-modal": "true", "aria-label": placeholder,
      onClick: function (e) { e.stopPropagation(); },
    },
      React.createElement(SearchOverlayHeader, {
        inputRef: inputRef, query: query, placeholder: placeholder, status: status, archiveMode: archiveMode,
        onChange: setQuery,
        onClear: function () { setQuery(""); if (inputRef.current) inputRef.current.focus(); },
        onClose: onClose, t: t,
      }),
      React.createElement(SearchOverlayFilters, {
        searchTypes: searchTypes, activeType: activeType, archiveMode: archiveMode,
        onSelectType: function (id) { setActiveType(id); setSelectedIndex(0); if (inputRef.current) inputRef.current.focus(); },
        onToggleArchive: function (next) { setArchiveMode(next); setSelectedIndex(0); if (inputRef.current) inputRef.current.focus(); },
        t: t,
      }),
      React.createElement(SearchOverlayBody, {
        resultsRef: resultsRef, status: status, archiveMode: archiveMode,
        isIdleWorkbench: isIdleWorkbench, hasNoResults: status === "done" && totalCount === 0,
        quickActions: idleBundles.quickActions, recentItems: idleBundles.recentItems, idleCommands: idleBundles.idleCommands,
        paletteCommands: paletteCommands, paletteSettings: paletteSettings, groups: groups,
        results: results, searchTypeOrder: searchTypeOrder, query: query,
        selectedIndex: selectedIndex, handlers: handlers,
        onTryArchive: function () { setArchiveMode(true); setSelectedIndex(0); },
        onResetSearch: function () { setQuery(""); setActiveType("all"); if (inputRef.current) inputRef.current.focus(); },
        t: t,
      }),
      React.createElement(SearchOverlayFooter, { archiveMode: archiveMode, status: status, totalCount: totalCount, t: t })
    )
  );
}

window.CyreneUI.search = window.CyreneUI.register("search", {
  Overlay: SearchOverlay,
});
