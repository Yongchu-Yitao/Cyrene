import { guideVisual, TourIcon } from "./center-icons.jsx"

// Tutorial center: unified Cyrene floating card listing every guide grouped by
// module, with semantic category badges, inline step previews, and direct
// jump-to-step launch.
const { useState: useStateTc, useEffect: useEffectTc, useRef: useRefTc, useMemo: useMemoTc } = React;

function tourService() { return window.CyreneUI.require("tour"); }
function guidesService() { return window.CyreneUI.require("tour-guides"); }

function summarizeCatalog(catalog) {
  var total = 0;
  var completed = 0;
  catalog.forEach(function (module) {
    total += module.guides.length;
    module.guides.forEach(function (guide) { if (guide.done) completed += 1; });
  });
  return { total: total, completed: completed, percent: total ? Math.round((completed / total) * 100) : 0 };
}

function findSelectedEntry(catalog, selectedId) {
  for (var i = 0; i < catalog.length; i += 1) {
    for (var j = 0; j < catalog[i].guides.length; j += 1) {
      if (catalog[i].guides[j].id === selectedId) {
        return { entry: catalog[i].guides[j], module: catalog[i] };
      }
    }
  }
  return { entry: null, module: null };
}

function filterCatalog(catalog, query, t) {
  var q = String(query || "").trim().toLowerCase();
  if (!q) return catalog;
  return catalog.map(function (module) {
    var modLabel = t(module.labelKey).toLowerCase();
    var matched = module.guides.filter(function (guide) {
      return modLabel.indexOf(q) >= 0
        || t(guide.titleKey).toLowerCase().indexOf(q) >= 0
        || t(guide.descKey).toLowerCase().indexOf(q) >= 0;
    });
    return { id: module.id, labelKey: module.labelKey, guides: matched };
  }).filter(function (module) { return module.guides.length > 0; });
}

function TourCenterHeader({ summary, onClose, t }) {
  return React.createElement("header", { className: "tour-center-head" },
    React.createElement("div", { className: "tour-center-head-copy" },
      React.createElement("h2", null, t("tour.center.title")),
      React.createElement("p", null, t("tour.center.subtitle"))
    ),
    React.createElement("div", { className: "tour-center-head-right" },
      React.createElement("div", {
        className: "tour-center-progress",
        role: "progressbar",
        "aria-label": t("tour.center.done"),
        "aria-valuemin": "0",
        "aria-valuemax": "100",
        "aria-valuenow": String(summary.percent),
      },
        React.createElement("div", { className: "tour-center-progress-row" },
          React.createElement("span", null, t("tour.center.done")),
          React.createElement("strong", null, summary.completed + " / " + summary.total)
        ),
        React.createElement("div", { className: "tour-center-progress-track" },
          React.createElement("span", { style: { width: summary.percent + "%" } })
        )
      ),
      React.createElement("button", {
        type: "button",
        className: "tour-center-close",
        onClick: onClose,
        title: t("common.close"),
        "aria-label": t("common.close"),
      }, React.createElement(TourIcon, { name: "close", size: 15 }))
    )
  );
}

function TourCenterSidebar({ catalog, query, onQueryChange, selectedId, onSelect, t }) {
  return React.createElement("nav", { className: "tour-center-list", "aria-label": t("tour.center.listLabel") },
    React.createElement("div", { className: "tour-center-search" },
      React.createElement("span", { className: "tour-center-search-icon", "aria-hidden": "true" },
        React.createElement(TourIcon, { name: "search", size: 14 })
      ),
      React.createElement("input", {
        type: "text",
        value: query,
        onChange: function (e) { onQueryChange(e.target.value); },
        placeholder: t("tour.center.searchPlaceholder"),
        "aria-label": t("tour.center.searchPlaceholder"),
      }),
      query && React.createElement("button", {
        type: "button",
        className: "tour-center-search-clear",
        onClick: function () { onQueryChange(""); },
        "aria-label": t("common.close"),
      }, React.createElement(TourIcon, { name: "close", size: 12 }))
    ),
    React.createElement("div", { className: "tour-center-list-scroll" },
      catalog.length === 0 && React.createElement("div", { className: "tour-center-empty" }, t("tour.center.searchEmpty")),
      catalog.map(function (module) {
        return React.createElement("div", { className: "tour-center-module", key: module.id },
          React.createElement("div", { className: "tour-center-module-title" }, t(module.labelKey)),
          module.guides.map(function (guide) {
            var visual = guideVisual(guide.id, module.id);
            var isActive = selectedId === guide.id;
            return React.createElement("button", {
              type: "button",
              key: guide.id,
              className: "tour-center-guide" + (isActive ? " active" : "") + (guide.done ? " is-done" : ""),
              onClick: function () { onSelect(guide.id); },
              "aria-pressed": isActive ? "true" : "false",
            },
              React.createElement("span", { className: "tour-badge-icon is-" + visual.cat, "aria-hidden": "true" },
                React.createElement(TourIcon, { name: visual.icon, size: 14 })
              ),
              React.createElement("span", { className: "tour-center-guide-main" },
                React.createElement("b", null, t(guide.titleKey)),
                React.createElement("small", null, t("tour.center.meta", { minutes: guide.minutes, steps: guide.total }))
              ),
              guide.done && React.createElement("span", { className: "tour-center-guide-check", "aria-label": t("tour.center.done") },
                React.createElement(TourIcon, { name: "check", size: 12 })
              )
            );
          })
        );
      })
    )
  );
}

function TourCenterMobilePicker({ catalog, selectedId, onSelect, t }) {
  return React.createElement("div", { className: "tour-center-mobile-picker" },
    React.createElement("label", { htmlFor: "tour-center-guide-select" }, t("tour.center.listLabel")),
    React.createElement("select", {
      id: "tour-center-guide-select",
      value: selectedId || "",
      onChange: function (e) { onSelect(e.target.value); },
    }, catalog.map(function (module) {
      return React.createElement("optgroup", { key: module.id, label: t(module.labelKey) },
        module.guides.map(function (guide) {
          return React.createElement("option", { key: guide.id, value: guide.id },
            (guide.done ? t("tour.center.done") + " · " : "") + t(guide.titleKey)
          );
        })
      );
    }))
  );
}

function TourCenterDetail({ catalog, selected, selectedModule, selectedGuide, onSelect, onStart, onReset, t }) {
  var visual = guideVisual(selectedGuide.id, selectedModule && selectedModule.id);
  var interactiveCount = selectedGuide.steps.filter(function (s) { return !!s.target; }).length;
  var docCount = selectedGuide.steps.length - interactiveCount;
  var breakdown = t("tour.center.stepBreakdown", { interactive: interactiveCount, doc: docCount });

  return React.createElement("div", { className: "tour-center-detail" },
    React.createElement(TourCenterMobilePicker, { catalog: catalog, selectedId: selected.id, onSelect: onSelect, t: t }),
    React.createElement("div", { className: "tour-center-detail-scroll" },
      React.createElement("div", { className: "tour-center-detail-heading" },
        React.createElement("span", { className: "tour-badge-icon is-lg is-" + visual.cat, "aria-hidden": "true" },
          React.createElement(TourIcon, { name: visual.icon, size: 19 })
        ),
        React.createElement("div", { className: "tour-center-detail-copy" },
          React.createElement("div", { className: "tour-center-detail-kicker-row" },
            selectedModule && React.createElement("span", { className: "tour-center-detail-kicker is-" + visual.cat }, t(selectedModule.labelKey)),
            React.createElement("span", { className: "tour-center-detail-meta" },
              t("tour.center.meta", { minutes: selected.minutes, steps: selected.total })
            )
          ),
          React.createElement("div", { className: "tour-center-detail-title" }, t(selectedGuide.titleKey)),
          React.createElement("div", { className: "tour-center-detail-desc" }, t(selectedGuide.descKey))
        )
      ),
      React.createElement("ol", { className: "tour-center-detail-steps" },
        selectedGuide.steps.map(function (step, idx) {
          var stepTitle = t("tour." + selectedGuide.id + "." + step.id + ".title", null, step.id);
          var stepBody = t(step.bodyKey || ("tour." + selectedGuide.id + "." + step.id + ".body"), null, "");
          var isInteractive = !!step.target;
          return React.createElement("li", { key: step.id },
            React.createElement("button", {
              type: "button",
              className: "tour-center-step" + (isInteractive ? "" : " tour-center-step-doc"),
              onClick: function () { onStart(selected.id, idx); },
              title: t("tour.center.jumpHint"),
            },
              React.createElement("span", { className: "tour-center-step-index is-" + visual.cat }, idx + 1),
              React.createElement("span", { className: "tour-center-step-copy" },
                React.createElement("span", { className: "tour-center-step-label" }, stepTitle),
                stepBody && React.createElement("span", { className: "tour-center-step-desc" }, stepBody)
              ),
              React.createElement("span", { className: "tour-center-step-kind" + (isInteractive ? " is-interactive" : "") },
                isInteractive ? t("tour.center.kind.spotlight") : t("tour.center.kind.doc")
              )
            )
          );
        })
      )
    ),
    React.createElement("div", { className: "tour-center-detail-footer" },
      selected.done
        ? React.createElement("div", { className: "tour-center-detail-done" },
            React.createElement("span", { className: "tour-center-done-icon", "aria-hidden": "true" },
              React.createElement(TourIcon, { name: "check", size: 12 })
            ),
            React.createElement("span", null, t("tour.center.done")),
            React.createElement("button", { type: "button", className: "tour-center-reset", onClick: onReset },
              t("tour.center.reset")
            )
          )
        : React.createElement("span", { className: "tour-center-footer-meta" }, breakdown),
      React.createElement("button", {
        type: "button",
        className: "tour-center-start-btn",
        onClick: function () { onStart(selected.id, 0); },
      },
        React.createElement(TourIcon, { name: "play", size: 13 }),
        React.createElement("span", null, selected.done ? t("tour.center.replay") : t("tour.center.start"))
      )
    )
  );
}

function TutorialCenter({ onClose, onStart, initialGuideId }) {
  var { t } = window.CyreneUI.require("i18n").use();
  var catalog = tourService().catalog();
  var [selectedId, setSelectedId] = useStateTc(initialGuideId || null);
  var [query, setQuery] = useStateTc("");
  var panelRef = useRefTc(null);

  useEffectTc(function () {
    var prevActive = document.activeElement;
    if (panelRef.current) panelRef.current.focus();
    return function () {
      if (prevActive && typeof prevActive.focus === "function") prevActive.focus();
    };
  }, []);

  useEffectTc(function () {
    function onKey(e) {
      if (e.key === "Escape") onClose();
    }
    window.addEventListener("keydown", onKey);
    return function () { window.removeEventListener("keydown", onKey); };
  }, [onClose]);

  var filteredCatalog = useMemoTc(function () {
    return filterCatalog(catalog, query, t);
  }, [catalog, query, t]);

  var firstGuideId = null;
  for (var ci = 0; ci < catalog.length; ci += 1) {
    if (catalog[ci].guides.length) { firstGuideId = catalog[ci].guides[0].id; break; }
  }
  useEffectTc(function () {
    if (!selectedId && firstGuideId) setSelectedId(firstGuideId);
  }, [selectedId, firstGuideId]);

  var resolved = findSelectedEntry(catalog, selectedId || firstGuideId);
  var selected = resolved.entry;
  var selectedGuide = selected ? guidesService().find(selected.id) : null;
  var summary = useMemoTc(function () { return summarizeCatalog(catalog); }, [catalog]);

  return React.createElement("div", {
    className: "tour-center-overlay",
    onClick: function (e) { if (e.target === e.currentTarget) onClose(); },
  },
    React.createElement("div", {
      className: "tour-center-panel",
      ref: panelRef,
      tabIndex: -1,
      role: "dialog",
      "aria-modal": "true",
      "aria-label": t("tour.center.title"),
      onClick: function (e) { e.stopPropagation(); },
    },
      React.createElement(TourCenterHeader, { summary: summary, onClose: onClose, t: t }),
      React.createElement("div", { className: "tour-center-body" },
        React.createElement(TourCenterSidebar, {
          catalog: filteredCatalog, query: query, onQueryChange: setQuery,
          selectedId: selected ? selected.id : null, onSelect: setSelectedId, t: t,
        }),
        selectedGuide && React.createElement(TourCenterDetail, {
          catalog: catalog, selected: selected, selectedModule: resolved.module,
          selectedGuide: selectedGuide, onSelect: setSelectedId, onStart: onStart,
          onReset: function () { tourService().setDone(selected.id, false); }, t: t,
        })
      )
    )
  );
}

window.CyreneUI.register("tour-center", { Overlay: TutorialCenter });
