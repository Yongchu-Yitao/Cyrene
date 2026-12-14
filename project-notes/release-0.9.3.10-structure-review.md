# 0.9.3.10 structural review

Reviewed worker stopping and reconciliation modules, scheduler capacity changes, and durable observer delivery. New helper modules separate stop and evidence responsibilities from the scheduler. Record only measured scope increases; global thresholds and runtime features are unchanged for this check.

| Scope | Metric | Before | After |
| --- | --- | --- | --- |
| `src/cyrene/plugins/builtin/cyrene_boost/reconciliation.py::worker_evidence` | decisions | 20 | 39 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py` | module_lines | 1972 | 1984 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService` | methods | 39 | 45 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService._is_stale_or_duplicate_event` | decisions | 24 | 26 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.steer` | lines | 176 | 183 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.steer` | decisions | 56 | 59 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.ask` | lines | 117 | 119 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.ask` | decisions | 20 | 21 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.user_message` | lines | 194 | 201 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.user_message` | decisions | 44 | 47 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService._apply_task_event_locked` | lines | 182 | 198 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService._apply_task_event_locked` | decisions | 55 | 63 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService._apply_task_event_locked` | nesting | 5 | 6 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.reconcile_group` | nesting | 6 | 7 |
| `src/cyrene/plugins/builtin/cyrene_boost/stopping.py::stop_workers` | decisions | 20 | 36 |
| `src/cyrene/plugins/builtin/cyrene_boost/store.py::BoostStore` | methods | 25 | 26 |
| `src/cyrene/plugins/builtin/session_management/host.py::WorkbenchHost._deliver` | decisions | 20 | 21 |
| `src/cyrene/plugins/builtin/session_management/service.py::SessionManagementService` | methods | 34 | 35 |
| `src/cyrene/plugins/builtin/session_management/store.py::Store` | methods | 30 | 31 |
