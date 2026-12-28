# 0.9.4.2 structural review

Reviewed Duplex arbitration, generation barriers, streaming side replies, voice ordering, observer attachment and conversation persistence. Existing coordinator and responder ownership is retained. Record measured scope increases only; global thresholds and runtime behavior are unchanged for validation. Regression coverage includes direct tools, overlapping side replies, cancellation, generation changes and database migration.

| Scope | Metric | Before | After |
| --- | --- | --- | --- |
| `src/cyrene/plugins/builtin/cyrene_duplex/arbitrator.py::ParallelArbitrator.classify_tier0` | lines | 145 | 146 |
| `src/cyrene/plugins/builtin/cyrene_duplex/arbitrator.py::ParallelArbitrator.classify_heuristic` | lines | 110 | 186 |
| `src/cyrene/plugins/builtin/cyrene_duplex/arbitrator.py::ParallelArbitrator.classify_heuristic` | decisions | 20 | 38 |
| `src/cyrene/plugins/builtin/cyrene_duplex/coordinator.py` | module_lines | 1635 | 2029 |
| `src/cyrene/plugins/builtin/cyrene_duplex/coordinator.py::DuplexCoordinator` | methods | 47 | 55 |
| `src/cyrene/plugins/builtin/cyrene_duplex/coordinator.py::DuplexCoordinator.on_main_stream_finished` | lines | 99 | 179 |
| `src/cyrene/plugins/builtin/cyrene_duplex/coordinator.py::DuplexCoordinator.on_main_stream_finished` | decisions | 20 | 62 |
| `src/cyrene/plugins/builtin/cyrene_duplex/coordinator.py::DuplexCoordinator.on_main_stream_finished` | nesting | 5 | 6 |
| `src/cyrene/plugins/builtin/cyrene_duplex/coordinator.py::DuplexCoordinator.admit_input` | lines | 106 | 116 |
| `src/cyrene/plugins/builtin/cyrene_duplex/coordinator.py::DuplexCoordinator._arbitrate_and_apply` | decisions | 20 | 23 |
| `src/cyrene/plugins/builtin/cyrene_duplex/coordinator.py::DuplexCoordinator._apply_decision` | lines | 197 | 227 |
| `src/cyrene/plugins/builtin/cyrene_duplex/coordinator.py::DuplexCoordinator._apply_decision` | decisions | 37 | 38 |
| `src/cyrene/plugins/builtin/cyrene_duplex/coordinator.py::DuplexCoordinator._execute_side_reply` | lines | 99 | 184 |
| `src/cyrene/plugins/builtin/cyrene_duplex/coordinator.py::DuplexCoordinator._execute_side_reply` | decisions | 20 | 21 |
| `src/cyrene/workbench/chat/chat_runs.py` | module_lines | 2287 | 2351 |
| `src/cyrene/workbench/chat/chat_runs.py::_notify_duplex_stream_observer` | decisions | 23 | 32 |
| `src/cyrene/workbench/chat/chat_runs.py::_notify_duplex_stream_observer` | nesting | 7 | 10 |
