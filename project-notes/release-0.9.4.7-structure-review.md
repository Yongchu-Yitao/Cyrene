# 0.9.4.7 structural review

Reviewed plugin UI contributions, trust controls, notification routing, workspace trash and cleanup, permission shell targeting, adaptive chat rails, context tool usage and voice hot paths. New modules separate contribution validation, notification delivery, shell parsing, view bridges and viewport planning. Existing and new feature behavior must be preserved when resolving validation failures; global limits remain unchanged. Record any explicitly reviewed scope increases below.

## Reviewed Python scopes

These additions implement plugin contribution serialization, asset validation, notification envelopes and delivery, tool-use statistics, voice-mode sequencing, and workspace lifecycle handling. Reviewed exact own-scope measurements; no global limit or behavior changes.

- `src/cyrene/platform/settings_service.py::_normalize`: decisions 53 → 56
- `src/cyrene/platform/settings_service.py::_normalize`: nesting 8 → 10
- `src/cyrene/plugins/application.py`: module_lines 1255 → 1516
- `src/cyrene/plugins/application.py::PluginApplicationHost`: methods 43 → 48
- `src/cyrene/plugins/application.py::PluginApplicationHost.workbench_contributions`: lines 99 → 146
- `src/cyrene/plugins/application.py::PluginApplicationHost.workbench_contributions`: decisions 20 → 31
- `src/cyrene/plugins/application.py::PluginApplicationHost.frontend_asset_path`: decisions 27 → 52
- `src/cyrene/plugins/builtin/cyrene_duplex/audio_floor.py::AudioFloorManager`: methods 29 → 30
- `src/cyrene/plugins/builtin/cyrene_duplex/coordinator.py::DuplexCoordinator._arbitrate_and_apply`: lines 99 → 104
- `src/cyrene/plugins/builtin/cyrene_plugin_development/tools.py`: module_lines 1539 → 1576
- `src/cyrene/plugins/notifications.py::_sanitize_actions`: decisions 20 → 21
- `src/cyrene/plugins/notifications.py::NotificationHub._run_interceptors`: decisions 20 → 23
- `src/cyrene/plugins/notifications.py::NotificationHub.update`: decisions 20 → 39
- `src/cyrene/plugins/ui_contributions.py`: module_lines 1000 → 1037
- `src/cyrene/plugins/ui_contributions.py::WorkbenchThemeContribution.__post_init__`: decisions 20 → 28
- `src/cyrene/plugins/validation.py::validate_pack_directory`: lines 164 → 186
- `src/cyrene/plugins/validation.py::validate_pack_directory`: decisions 93 → 102
- `src/cyrene/workbench/application/notifications.py::upsert_notification`: decisions 20 → 40
- `src/cyrene/workbench/application/notifications.py::list_notifications`: decisions 20 → 30
- `src/cyrene/workbench/chat/chat_groups.py`: module_lines 1240 → 1247
- `src/cyrene/workbench/chat/conversation_context_service.py`: module_lines 2285 → 2440
- `src/cyrene/workbench/chat/conversation_context_service.py::_tool_calls_layer`: lines 99 → 108
- `src/cyrene/workbench/chat/conversation_context_service.py::_tool_calls_layer`: decisions 20 → 31
- `src/cyrene/workbench/http/plugins.py`: module_lines 1000 → 1099
- `src/cyrene/workbench/http/plugins.py::plugin_registry_status`: lines 116 → 144
- `src/cyrene/workbench/http/plugins.py::register_plugin_routes`: lines 297 → 443
- `src/cyrene/workbench/http/plugins.py::register_plugin_routes.api_plugin_pack_notify`: decisions 20 → 23

## Reviewed JavaScript scopes

Translation catalogs each add a plugin UI translation module import. Exact measured additions only.

- src/cyrene/workbench/webui/frontend/shared/i18n/catalog-en.jsx: module_lines 4466 → 4467
- src/cyrene/workbench/webui/frontend/shared/i18n/catalog-zh.jsx: module_lines 4466 → 4467
