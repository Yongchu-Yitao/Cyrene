# 0.9.3.11 structural review

Reviewed side-chat branching, topbar contributions, browser keyboard operations, context bounds and permission rendering. Existing ownership is retained with dedicated side-chat and keyboard modules. Record only measured changes; no global thresholds or runtime features change for checks.

| Scope | Metric | Before | After |
| --- | --- | --- | --- |
| `src/cyrene/core/context/compaction.py::compact_messages` | decisions | 20 | 23 |
| `src/cyrene/core/context/projection.py::_project_prepared_messages` | lines | 302 | 313 |
| `src/cyrene/core/context/projection.py::_project_prepared_messages` | decisions | 126 | 133 |
| `src/cyrene/core/plugin/core_impl/bash.py::bash` | lines | 99 | 107 |
| `src/cyrene/core/plugin/core_impl/permission_boundaries.py` | module_lines | 1033 | 1171 |
| `src/cyrene/core/plugin/core_impl/permission_boundaries.py::_inspect_readonly_test_segment` | decisions | 20 | 26 |
| `src/cyrene/core/plugin/core_impl/permission_boundaries.py::_is_benign_readonly_segment` | decisions | 21 | 27 |
| `src/cyrene/core/plugin/permission_grants.py::permission_question` | decisions | 20 | 22 |
| `src/cyrene/core/session.py` | module_lines | 5424 | 5460 |
| `src/cyrene/core/session.py::AgentSession._mount_turn_context` | decisions | 24 | 34 |
| `src/cyrene/plugins/application.py` | module_lines | 1030 | 1064 |
| `src/cyrene/plugins/application.py::PluginApplicationHost.attach` | lines | 106 | 107 |
| `src/cyrene/plugins/builtin/cyrene_browser/browser_key_press.py::_tool_browser_key_press` | lines | 99 | 116 |
| `src/cyrene/plugins/builtin/cyrene_browser/browser_key_press.py::_tool_browser_key_press` | decisions | 20 | 25 |
| `src/cyrene/plugins/builtin/cyrene_browser/runtime.py` | module_lines | 4101 | 4686 |
| `src/cyrene/plugins/builtin/cyrene_browser/runtime.py::_BrowserSession` | methods | 60 | 65 |
| `src/cyrene/plugins/builtin/cyrene_browser/runtime.py::_BrowserSession.press_key` | nesting | 5 | 6 |
| `src/cyrene/plugins/builtin/cyrene_browser/runtime.py::_normalize_playwright_key` | decisions | 20 | 32 |
| `src/cyrene/plugins/builtin/cyrene_browser/runtime.py::_normalize_playwright_key` | nesting | 5 | 7 |
| `src/cyrene/plugins/builtin/cyrene_model/deepseek_requests.py::restore_reasoning` | decisions | 30 | 31 |
| `src/cyrene/plugins/builtin/cyrene_plugin_development/tools.py` | module_lines | 1499 | 1524 |
| `src/cyrene/plugins/builtin/cyrene_remote_desktop/application.py::_sync_remote_desktop_island` | decisions | 20 | 28 |
| `src/cyrene/plugins/contributions.py::_validate_topbar_islands` | decisions | 20 | 30 |
| `src/cyrene/plugins/validation.py::validate_pack_directory` | lines | 109 | 135 |
| `src/cyrene/plugins/validation.py::validate_pack_directory` | decisions | 53 | 71 |
| `src/cyrene/workbench/chat/conversation_context_service.py` | module_lines | 2241 | 2285 |
| `src/cyrene/workbench/chat/conversation_context_service.py::AgentContextRepository._read_tree` | lines | 197 | 198 |
| `src/cyrene/workbench/http/plugins.py::plugin_registry_status` | lines | 114 | 116 |
| `electron/browser/browser-keyboard.js::resolveKeyToken` | lines | 99 | 109 |
| `electron/browser/browser-keyboard.js::browserFocusTargetInPage` | decisions | 20 | 22 |
| `electron/main.js` | module_lines | 6490 | 6902 |
| `electron/main.js::BrowserTabManager` | methods | 113 | 122 |
| `electron/main.js::BrowserTabManager._dispatchClick` | lines | 131 | 134 |
| `electron/main.js::BrowserTabManager._dispatchClick` | decisions | 61 | 71 |
| `electron/main.js::BrowserTabManager._focusRefForKeyboard` | decisions | 20 | 29 |
| `electron/main.js::BrowserTabManager.keyPress` | lines | 99 | 109 |
| `electron/main.js::BrowserTabManager.keyPress` | decisions | 20 | 60 |
| `electron/main.js::BrowserTabManager.keyPress` | nesting | 5 | 6 |
| `electron/main.js::BrowserTabManager.keyDown` | decisions | 20 | 27 |
| `electron/main.js::BrowserTabManager.keyType` | lines | 99 | 113 |
| `electron/main.js::BrowserTabManager.keyType` | decisions | 20 | 68 |
| `electron/main.js::BrowserTabManager.keyType` | nesting | 5 | 8 |
