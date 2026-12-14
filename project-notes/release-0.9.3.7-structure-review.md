# 0.9.3.7 structural review

Reviewed Boost deduplication, approval handling, queued resumption, durable notifications and per-target session delivery. Existing module ownership is retained. Record only measured changes; no global thresholds or runtime features were changed for checks.

| Scope | Metric | Before | After |
| --- | --- | --- | --- |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py` | module_lines | 1599 | 1972 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService` | methods | 33 | 39 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService._record_event_checkpoint` | decisions | 20 | 24 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService._is_stale_or_duplicate_event` | decisions | 20 | 24 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.dispatch` | lines | 169 | 181 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.dispatch` | decisions | 65 | 71 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService._schedule_locked` | lines | 111 | 133 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService._schedule_locked` | decisions | 32 | 40 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.steer` | lines | 121 | 176 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.steer` | decisions | 34 | 56 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.steer` | nesting | 6 | 7 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.control` | lines | 160 | 232 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.control` | decisions | 52 | 81 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.user_message` | lines | 154 | 194 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.user_message` | decisions | 29 | 44 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.user_message` | nesting | 7 | 9 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.answer_approval` | decisions | 20 | 31 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService._apply_task_event_locked` | lines | 159 | 182 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService._apply_task_event_locked` | decisions | 43 | 55 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.reconcile_group` | decisions | 33 | 37 |
| `src/cyrene/plugins/builtin/cyrene_boost/store.py::BoostStore._init_schema` | lines | 99 | 111 |
| `src/cyrene/plugins/builtin/session_management/service.py::SessionManagementService` | methods | 31 | 34 |
| `src/cyrene/plugins/model_router.py` | module_lines | 1107 | 1124 |
| `src/cyrene/workbench/http/workbench/chat_routes/run_send_routes.py` | module_lines | 1826 | 1828 |
