# 0.9.3.12 structural review

Reviewed assistant context routing, plugin icon resources and activation, and native browser picker ownership. Existing module ownership is retained. Record only measured increases; no global thresholds or runtime features change for checks.

| Scope | Metric | Before | After |
| --- | --- | --- | --- |
| `src/cyrene/core/context/tasks.py` | module_lines | 1051 | 1103 |
| `src/cyrene/core/context/tasks.py::TaskContexts.execute` | decisions | 20 | 22 |
| `src/cyrene/core/context/tasks.py::TaskContexts._switch` | decisions | 20 | 33 |
| `src/cyrene/core/plugin/core_impl/capacity.py::setup_capacity` | lines | 99 | 118 |
| `src/cyrene/core/session.py` | module_lines | 5460 | 5466 |
| `src/cyrene/plugins/application.py` | module_lines | 1064 | 1255 |
| `src/cyrene/plugins/application.py::PluginApplicationHost` | methods | 37 | 43 |
| `src/cyrene/plugins/application.py::PluginApplicationHost` | fields | 28 | 31 |
| `src/cyrene/plugins/application.py::PluginApplicationHost.frontend_asset_path` | decisions | 20 | 27 |
| `src/cyrene/plugins/application.py::PluginApplicationHost._attach_single_pack` | decisions | 20 | 26 |
| `src/cyrene/plugins/application.py::PluginApplicationHost.reconcile_activation` | decisions | 20 | 22 |
| `src/cyrene/plugins/builtin/cyrene_cards/application.py::setup_application` | lines | 118 | 142 |
| `src/cyrene/plugins/builtin/cyrene_plugin_development/tools.py` | module_lines | 1524 | 1539 |
| `src/cyrene/plugins/builtin/session_management/__init__.py::_tool.handler` | nesting | 5 | 6 |
| `src/cyrene/plugins/builtin/session_management/context.py::setup_assistant_context_anchor` | lines | 99 | 121 |
| `src/cyrene/plugins/builtin/session_management/context.py::setup_assistant_context_anchor.mount` | lines | 99 | 108 |
| `src/cyrene/plugins/builtin/session_management/context.py::setup_assistant_context_anchor.mount` | decisions | 20 | 39 |
| `src/cyrene/plugins/builtin/session_management/store.py::Store` | methods | 31 | 33 |
| `src/cyrene/plugins/contributions.py::_validate_topbar_islands` | decisions | 30 | 32 |
| `src/cyrene/plugins/validation.py::validate_pack_directory` | lines | 135 | 164 |
| `src/cyrene/plugins/validation.py::validate_pack_directory` | decisions | 71 | 93 |
| `electron/browser/browser-tab-picker-owner.js::BrowserTabPicker.tabPickerBounds` | decisions | 20 | 22 |
| `electron/browser/browser-tab-picker-owner.js::BrowserTabPicker.setTabPicker` | decisions | 20 | 30 |
| `electron/main.js` | module_lines | 6902 | 6985 |
| `electron/main.js::BrowserTabManager.handleTabPickerAction` | decisions | 20 | 23 |
| `electron/main.js::BrowserTabManager.syncAttachedView` | decisions | 46 | 48 |
