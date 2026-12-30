// Dynamic WORKBENCH_SETTINGS_PAGE registry integration and page renderer.

import { PluginView, pluginLocalizedField } from "../../platform/plugins.jsx"
import { PluginSettingsSchemaForm } from "../../shared/settings/schema-form.jsx"
import { workbenchServices } from "../../shared/runtime/services.jsx"

var { useEffect: usePageEffect, useState: usePageState } = React;

function usePluginSettingsPages() {
  var [pages, setPages] = usePageState(function () {
    try {
      var snap = workbenchServices.plugins().snapshot();
      return Array.isArray(snap && snap.workbenchSettingsPages) ? snap.workbenchSettingsPages : [];
    } catch (error) { return []; }
  });
  usePageEffect(function () {
    try {
      return workbenchServices.plugins().subscribe(function (snap) {
        setPages(Array.isArray(snap && snap.workbenchSettingsPages) ? snap.workbenchSettingsPages : []);
      });
    } catch (error) { return undefined; }
  }, []);
  return pages;
}

function mergePluginSettingsConfig(baseTabsById, baseGroups, pluginPages) {
  var list = Array.isArray(pluginPages) ? pluginPages.slice().sort(function (a, b) {
    return Number(a.order || 100) - Number(b.order || 100);
  }) : [];
  if (!list.length) {
    return { tabsById: baseTabsById, groups: baseGroups, pageById: {} };
  }
  var tabsById = Object.assign({}, baseTabsById);
  var pageById = {};
  var extraGroupIds = [];
  list.forEach(function (page) {
    var id = String(page && page.id || "");
    if (!id || tabsById[id]) return;
    pageById[id] = page;
    tabsById[id] = {
      id: id,
      labelKey: "",
      title: pluginLocalizedField(page, "title") || page.title || id,
      icon: "puzzle",
      isPluginPage: true,
      page: page,
    };
    extraGroupIds.push(id);
  });
  var groups = baseGroups.slice();
  if (extraGroupIds.length) {
    groups.push({ labelKey: "settings.page.pluginPages", icon: "puzzle", ids: extraGroupIds });
  }
  return { tabsById: tabsById, groups: groups, pageById: pageById };
}

function renderSettingsSlot(slotId, page) {
  try {
    var slots = workbenchServices.pluginSlots();
    if (slots && typeof slots.PluginSlot === "function") {
      return React.createElement(slots.PluginSlot, { name: slotId, context: { page: page } });
    }
  } catch (error) {}
  return null;
}

function shouldShowPluginSchemaForm(page) {
  if (!page.view && !page.slot_id) return true;
  return Array.isArray(page.fields) && page.fields.length > 0;
}

function buildSettingsViewPayload(page, title) {
  return { packId: page.pack_id, viewId: page.view, instanceId: "settings:" + page.id, title: title };
}

function resolveTabTitle(tabsById, tab, t) {
  var item = tabsById[tab];
  if (!item) return "";
  return item.title || t(item.labelKey);
}

function resolvePluginPageCopy(page) {
  return {
    title: pluginLocalizedField(page, "title") || page.title || page.id,
    desc: pluginLocalizedField(page, "description") || page.description || "",
  };
}

function PluginSettingsPagePanel({ page, project, t }) {
  if (!page) return null;
  var copy = resolvePluginPageCopy(page);
  var projectId = project ? String(project.id || "") : "";
  return (
    <div className="settings-panel wb-plugin-settings-page">
      <div className="wb-plugin-settings-head">
        <h2>{copy.title}</h2>
        {copy.desc ? <p>{copy.desc}</p> : null}
      </div>
      {shouldShowPluginSchemaForm(page) ? <PluginSettingsSchemaForm page={page} t={t} /> : null}
      {page.slot_id ? <div className="wb-plugin-settings-slot">{renderSettingsSlot(page.slot_id, page)}</div> : null}
      {page.view ? (
        <div className="wb-plugin-settings-view">
          <PluginView payload={buildSettingsViewPayload(page, copy.title)} projectId={projectId} />
        </div>
      ) : null}
    </div>
  );
}

export {
  PluginSettingsPagePanel,
  mergePluginSettingsConfig,
  resolveTabTitle,
  usePluginSettingsPages,
}
