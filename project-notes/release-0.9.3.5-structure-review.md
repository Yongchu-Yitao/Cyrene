# 0.9.3.5 structure review

Reviewed persistent per-chat Boost settings, propagation into runs and permission continuation, and active-group exclusion. Existing module ownership is unchanged. Recorded only measured increases; no global limits or runtime behavior changed to satisfy checks.

| Scope | Metric | Before | After |
| --- | --- | --- | --- |
| `src/cyrene/core/session.py` | module_lines | 5423 | 5424 |
| `src/cyrene/plugins/builtin/cyrene_boost/routes.py::register_routes` | lines | 105 | 108 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py` | module_lines | 1476 | 1499 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService` | methods | 29 | 30 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.dispatch` | lines | 168 | 169 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.steer` | lines | 117 | 119 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.steer` | decisions | 31 | 33 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.control` | lines | 156 | 160 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.control` | decisions | 50 | 52 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.user_message` | lines | 150 | 152 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.user_message` | decisions | 26 | 28 |
| `src/cyrene/workbench/chat/chat_application.py::public_chat_light` | lines | 116 | 117 |
| `src/cyrene/workbench/core_adapter/bridge.py` | module_lines | 1157 | 1160 |
| `src/cyrene/workbench/core_adapter/conversation_runtime.py` | module_lines | 1559 | 1573 |
| `src/cyrene/workbench/core_adapter/conversation_runtime.py::ConversationRuntime._open_bridge` | lines | 367 | 379 |
| `src/cyrene/workbench/core_adapter/conversation_runtime.py::ConversationRuntime._open_bridge` | decisions | 79 | 83 |
| `src/cyrene/workbench/http/workbench/chat_routes/collection_routes.py::_register_create_route` | lines | 156 | 157 |
| `src/cyrene/workbench/http/workbench/chat_routes/collection_routes.py::_register_create_route.api_workbench_create_chat` | lines | 149 | 150 |
| `src/cyrene/workbench/http/workbench/chat_routes/collection_routes.py::_register_create_route.api_workbench_create_chat` | decisions | 28 | 29 |
| `src/cyrene/workbench/http/workbench/chat_routes/detail_routes.py::_register_update_route` | lines | 243 | 255 |
| `src/cyrene/workbench/http/workbench/chat_routes/detail_routes.py::_register_update_route.api_workbench_update_chat` | lines | 232 | 244 |
| `src/cyrene/workbench/http/workbench/chat_routes/detail_routes.py::_register_update_route.api_workbench_update_chat` | decisions | 46 | 49 |
| `src/cyrene/workbench/http/workbench/chat_routes/fork_routes.py::_build_fork_chat` | decisions | 29 | 30 |
| `src/cyrene/workbench/http/workbench/chat_routes/run_answer_routes.py::_AnswerOperation` | fields | 35 | 36 |
| `src/cyrene/workbench/http/workbench/chat_routes/run_send_routes.py` | module_lines | 1807 | 1826 |
| `src/cyrene/workbench/http/workbench/chat_routes/run_send_routes.py::_SendOperation` | methods | 38 | 39 |
| `src/cyrene/workbench/http/workbench/chat_routes/run_send_routes.py::_SendOperation._select_model` | decisions | 25 | 28 |
