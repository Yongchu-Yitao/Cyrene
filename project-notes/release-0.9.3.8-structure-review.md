# 0.9.3.8 structural review

Reviewed Android update routing, package verification, narrow-screen navigation and task metadata display. Existing module ownership remains unchanged. Record only measured increases without changing global limits or runtime behavior for checks.

| Scope | Metric | Before | After |
| --- | --- | --- | --- |
| `src/cyrene/platform/updater.py` | module_lines | 1104 | 1156 |
| `src/cyrene/platform/updater.py::_restore_download_state` | decisions | 21 | 22 |
| `src/cyrene/plugins/builtin/cyrene_application/updates.py::handler` | decisions | 37 | 39 |
| `src/cyrene/workbench/webui/frontend/features/boost/boost-command-pane.jsx::BoostInlineDetail` | decisions | 20 | 24 |
| `src/cyrene/workbench/webui/frontend/features/settings/about.jsx::UpdateSection` | decisions | 128 | 137 |
| `src/cyrene/workbench/webui/frontend/features/shell/topbar-left-cluster.jsx::WorkbenchLeftViewTab` | decisions | 20 | 24 |
| `src/cyrene/workbench/webui/frontend/features/shell/topbar-runtime-dock.jsx::WorkbenchTopbarRuntimeDock` | lines | 99 | 100 |
| `src/cyrene/workbench/webui/frontend/features/shell/topbar.jsx::WorkbenchTopbar` | hooks | 29 | 31 |
| `src/cyrene/workbench/webui/frontend/features/shell/topbar.jsx::WorkbenchTopbar.handleTopbarItemKeyDown` | decisions | 29 | 30 |
| `src/cyrene/workbench/webui/frontend/features/shell/topbar.jsx::WorkbenchTopbar.<anonymous>.<anonymous>#20` | decisions | 20 | 48 |
| `src/cyrene/workbench/webui/frontend/features/shell/topbar.jsx::WorkbenchTopbar.<anonymous>#36` | decisions | 20 | 30 |
