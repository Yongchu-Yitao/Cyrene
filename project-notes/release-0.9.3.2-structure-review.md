# 0.9.3.2 structural review

The release adds a Boost-owned task-group service, routes, persistence, prompts and UI, while retaining session-management ownership of task execution. Permission changes classify scoped operations separately from high-risk deletion. History intervals remain owned by the history hook and persistence reader; live status and runtime dock have separate frontend modules.

The Boost service is a large orchestration module and remains maintenance debt. These scoped measurements record the submitted architecture; they do not claim lower complexity. No global thresholds, cycle checks or dependency rules are changed. No feature is removed or altered to satisfy structure checks.

| Scope | Metric | Previous | Submitted |
| --- | --- | --- | --- |
| `src/cyrene/core/plugin/core_impl/permission_boundaries.py` | module_lines | 1000 | 1033 |
| `src/cyrene/core/plugin/core_impl/permission_boundaries.py::_is_benign_readonly_segment` | decisions | 20 | 21 |
| `src/cyrene/core/plugin/core_impl/permission_boundaries.py::_scratch_target` | decisions | 20 | 27 |
| `src/cyrene/core/plugin/core_impl/permission_boundaries.py::_scratch_cleanup` | decisions | 20 | 28 |
| `src/cyrene/core/plugin/core_impl/permission_boundaries.py::_extract_overwrite_targets` | decisions | 20 | 24 |
| `src/cyrene/core/plugin/core_impl/permission_boundaries.py::_extract_overwrite_targets` | nesting | 5 | 6 |
| `src/cyrene/core/plugin/core_impl/permission_boundaries.py::_workspace_destructive_targets` | decisions | 20 | 31 |
| `src/cyrene/core/session.py` | module_lines | 5319 | 5342 |
| `src/cyrene/core/session.py::AgentSession._permission_requirement` | lines | 125 | 135 |
| `src/cyrene/plugins/builtin/cyrene_boost/routes.py::register_routes` | lines | 99 | 105 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py` | module_lines | 1000 | 1459 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService` | methods | 25 | 29 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService._resolve_highest_effort` | decisions | 20 | 31 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.dispatch` | lines | 99 | 168 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.dispatch` | decisions | 20 | 65 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService._schedule_locked` | lines | 99 | 106 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService._schedule_locked` | decisions | 20 | 32 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.steer` | lines | 99 | 115 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.steer` | decisions | 20 | 31 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.steer` | nesting | 5 | 6 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.ask` | lines | 99 | 105 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.control` | lines | 99 | 156 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.control` | decisions | 20 | 50 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.control` | nesting | 5 | 6 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.user_message` | lines | 99 | 145 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.user_message` | decisions | 20 | 26 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.user_message` | nesting | 5 | 7 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService._apply_task_event_locked` | lines | 99 | 155 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService._apply_task_event_locked` | decisions | 20 | 42 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.reconcile_group` | decisions | 20 | 26 |
| `src/cyrene/plugins/builtin/cyrene_code/terminal_routes.py::register_terminal_routes` | lines | 100 | 108 |
| `src/cyrene/plugins/builtin/session_management/service.py::SessionManagementService` | methods | 29 | 31 |
| `src/cyrene/workbench/chat/chat_runs.py` | module_lines | 2058 | 2085 |
| `src/cyrene/workbench/chat/chat_runs.py::ChatRun` | fields | 38 | 40 |
| `src/cyrene/workbench/core_adapter/conversation_runtime.py` | module_lines | 1469 | 1559 |
| `src/cyrene/workbench/core_adapter/conversation_runtime.py::ConversationRuntime` | methods | 35 | 36 |
| `src/cyrene/workbench/core_adapter/conversation_runtime.py::ConversationRuntime._open_bridge` | lines | 311 | 367 |
| `src/cyrene/workbench/core_adapter/conversation_runtime.py::ConversationRuntime._open_bridge` | decisions | 62 | 79 |
| `src/cyrene/workbench/core_adapter/conversation_runtime.py::ConversationRuntime._own_bridge` | lines | 196 | 215 |
| `src/cyrene/workbench/core_adapter/conversation_runtime.py::ConversationRuntime._own_bridge` | decisions | 64 | 66 |
| `src/cyrene/workbench/http/workbench/chat_routes/detail_routes.py::_register_get_route.api_workbench_get_chat` | decisions | 23 | 25 |
| `src/cyrene/workbench/http/workbench/chat_routes/run_send_routes.py` | module_lines | 1748 | 1807 |
| `src/cyrene/workbench/http/workbench/chat_routes/run_send_routes.py::_SendOperation` | methods | 36 | 38 |
| `src/cyrene/workbench/http/workbench/chat_routes/run_send_routes.py::_SendOperation` | fields | 30 | 31 |
| `src/cyrene/workbench/http/workbench/chat_routes/run_send_routes.py::_SendOperation._select_model` | decisions | 23 | 25 |
| `src/cyrene/workbench/http/workbench/chat_routes/run_send_routes.py::_SendOperation._run_turn` | lines | 99 | 100 |
| `src/cyrene/workbench/http/workbench/chat_routes/run_send_routes.py::_SendOperation._run_builtin` | lines | 200 | 202 |
| `src/cyrene/workbench/persistence/history_window.py::chat_window` | decisions | 20 | 21 |
| `src/cyrene/workbench/webui/frontend/features/chat/conversation.jsx::wbcRenderHistoryMessage` | decisions | 134 | 136 |
| `src/cyrene/workbench/webui/frontend/features/chat/history-window.jsx::useHistoryWindow.load` | decisions | 23 | 25 |
| `src/cyrene/workbench/webui/frontend/features/chat/split-pane.jsx::WbcChatSplit` | hooks | 23 | 24 |
| `src/cyrene/workbench/webui/frontend/features/shell/assistant-chat.jsx::AssistantChat` | lines | 129 | 132 |
