# 0.9.4.3 structural review

Reviewed lazy workbench loading, scoped refreshes, task and plugin isolation, shared model connections, Boost scheduling, Git worktree changes and continuous voice. Dedicated scheduling, talk, audio, runtime-state, recall and work-bridge modules reduce coordinator ownership. Record exact measured scope increases; global limits and runtime behavior are unchanged for validation.

| Scope | Metric | Before | After |
| --- | --- | --- | --- |
| `src/cyrene/core/context/router.py` | module_lines | 1000 | 1017 |
| `src/cyrene/core/session_fastpath.py::_can_append_inline_messages` | decisions | 20 | 31 |
| `src/cyrene/plugins/builtin/cyrene_boost/scheduling.py::_launch_one_task` | lines | 99 | 106 |
| `src/cyrene/plugins/builtin/cyrene_memory/service.py::MemoryService` | methods | 32 | 33 |
| `src/cyrene/workbench/core_adapter/conversation_runtime.py::ConversationRuntime` | methods | 37 | 38 |

Packaged-browser verification exposed eager registration before registry initialization. The entry now initializes the registry before dynamically evaluating the unchanged workbench module graph. Real Chromium loading of built assets verified bootstrap registration and zero page errors. Included the latest updater publishing-state message and its existing coverage.

Reviewed updater publishing-state feedback and structured diagnostic logging: module_lines 1156 → 1160. Only this measured scope is recorded.

The standalone PDF viewer now bundles independently to preserve registry-before-bridge initialization. PDF selection geometry and math checks pass in real Chromium; final startup-related Python checks: 367 passed, 2 skipped; WebUI: 553 passed; built workbench: zero page errors.

Latest user-facing diagnostic guidance reviewed; checks retain full detailed diagnostics in logs.
- `src/cyrene/platform/update_install.py::launch_update_restart`: lines 115 → 119.
- `src/cyrene/platform/updater.py`: module_lines 1160 → 1173.
