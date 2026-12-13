# 0.9.3.6 structural review

Reviewed Boost header progress, status, elapsed-time and close controls. Existing component ownership is retained. The header has 28 decisions versus the default 20; record this specific scope only. No global thresholds or runtime features change.

## Boost resume synchronization

Reviewed resume baselines, stale checkpoint filtering, and live-status reconciliation. Existing service ownership is retained; only measured scope changes are recorded, with no global threshold or runtime behavior changes for the check.

| Scope | Metric | Before | After |
| --- | --- | --- | --- |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py` | module_lines | 1499 | 1599 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService` | methods | 30 | 33 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService._schedule_locked` | lines | 110 | 111 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.steer` | lines | 119 | 121 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.steer` | decisions | 33 | 34 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.ask` | lines | 109 | 117 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.user_message` | lines | 152 | 154 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.user_message` | decisions | 28 | 29 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService._apply_task_event_locked` | lines | 156 | 159 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService._apply_task_event_locked` | decisions | 42 | 43 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.reconcile_group` | decisions | 26 | 33 |
| `src/cyrene/plugins/builtin/cyrene_boost/service.py::BoostGroupService.reconcile_group` | nesting | 5 | 6 |
