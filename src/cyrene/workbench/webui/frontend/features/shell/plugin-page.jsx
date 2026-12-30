// Full-page Workbench module renderer and dock item list for WORKBENCH_PAGE.

import { PluginView, pluginLocalizedField } from "../../platform/plugins.jsx"
import { WorkbenchIcon } from "../../shared/icons/icon-registry.jsx"
import { workbenchServices } from "../../shared/runtime/services.jsx"

var { useEffect: usePluginPageEffect, useState: usePluginPageState } = React;

function useWorkbenchPluginPages() {
  var [pages, setPages] = usePluginPageState(function () {
    try { return workbenchServices.pluginContributions().pages(); }
    catch (error) { return []; }
  });
  usePluginPageEffect(function () {
    try {
      return workbenchServices.plugins().subscribe(function () {
        setPages(workbenchServices.pluginContributions().pages());
      });
    } catch (error) { return undefined; }
  }, []);
  return pages;
}

function buildPluginDockItems(pages) {
  return (Array.isArray(pages) ? pages : []).map(function (page) {
    return {
      id: page.id,
      label: pluginLocalizedField(page, "title") || page.title || page.id,
      icon: (
        <WorkbenchIcon
          name={page.icon_name}
          asset={page.icon_asset}
          text={page.icon_text}
          packId={page.pack_id}
          size={18}
          fallback="sparkles"
        />
      ),
    };
  });
}

function renderPluginPageSlot(slotId, page, project) {
  try {
    var slots = workbenchServices.pluginSlots();
    if (slots && typeof slots.PluginSlot === "function") {
      return React.createElement(slots.PluginSlot, { name: slotId, context: { page: page, project: project } });
    }
  } catch (error) {}
  return null;
}

function resolvePluginPageHeader(page) {
  return {
    title: pluginLocalizedField(page, "title") || page.title || page.id,
    subtitle: pluginLocalizedField(page, "subtitle") || page.subtitle || "",
  };
}

function WorkbenchPluginPage({ pageId, project, t }) {
  var pages = useWorkbenchPluginPages();
  var page = pages.find(function (item) { return item && item.id === pageId; }) || null;
  if (!page) {
    return (
      <div className="workbench-empty">
        {t("plugins.page.unavailable", "This plugin page is disabled or unavailable.")}
      </div>
    );
  }
  var header = resolvePluginPageHeader(page);
  var projectId = project ? String(project.id || "") : "";
  return (
    <section className="workbench-plugin-page main-region" aria-label={header.title}>
      <header className="workbench-plugin-page-head">
        <span className="workbench-plugin-page-icon" aria-hidden="true">
          <WorkbenchIcon name={page.icon_name} asset={page.icon_asset} text={page.icon_text} packId={page.pack_id} size={18} fallback="sparkles" />
        </span>
        <div className="workbench-plugin-page-copy">
          <h1>{header.title}</h1>
          {header.subtitle ? <p>{header.subtitle}</p> : null}
        </div>
      </header>
      <div className="workbench-plugin-page-body">
        {page.slot_id ? renderPluginPageSlot(page.slot_id, page, project) : (
          page.view ? (
            <PluginView
              payload={{ packId: page.pack_id, viewId: page.view, instanceId: "page:" + page.id, title: header.title }}
              projectId={projectId}
            />
          ) : null
        )}
      </div>
    </section>
  );
}

export {
  WorkbenchPluginPage,
  buildPluginDockItems,
  useWorkbenchPluginPages,
}
