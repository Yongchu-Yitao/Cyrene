# 0.9.2.13 structural review

Reviewed the submitted incremental task reconciliation, ancestry reads, current-request ownership, dialogue compaction, model retry/reasoning reset and responsive-card changes. Each remains in its existing owning module. Learning history reads stop after six items; right-panel paint batches retain existing cancellation and collapse bounds.

Only measured scoped growth is accepted below. No global checker or limit changes. Runtime behavior is not rewritten to satisfy structural checks. Full release tests verify the integrated changes.

| Scope | Metric | Previous | Reviewed |
| --- | --- | --- | --- |
| `src/cyrene/core/context/body.py::sync_bodies` | decisions | 21 | 24 |
| `src/cyrene/core/context/graph_reads.py::latest_context_mount` | decisions | 20 | 21 |
| `src/cyrene/core/context/router.py::ContextStoreRouter` | methods | 42 | 43 |
| `src/cyrene/core/context/tasks.py::project_tasks` | lines | 99 | 100 |
| `src/cyrene/core/session.py` | module_lines | 5086 | 5099 |
| `src/cyrene/core/session.py::AgentSession._mount_turn_context` | decisions | 20 | 24 |
| `src/cyrene/core/session.py::AgentSession._compact_task_at_node` | lines | 144 | 151 |
| `src/cyrene/core/session.py::AgentSession._compact_task_at_node` | decisions | 29 | 33 |
| `src/cyrene/plugins/builtin/cyrene_model/_shared.py` | module_lines | 1317 | 1334 |
| `src/cyrene/plugins/builtin/cyrene_skills/learning_capture.py::LearningCaptureHooks._history_before` | nesting | 5 | 8 |
| `src/cyrene/workbench/chat/run_timeline.py::RunTimeline.apply` | lines | 125 | 138 |
| `src/cyrene/workbench/chat/run_timeline.py::RunTimeline.apply` | decisions | 82 | 88 |
| `src/cyrene/workbench/webui/frontend/features/chat/assistant-card-visuals.jsx::CardEmbed` | decisions | 23 | 30 |
| `src/cyrene/workbench/webui/frontend/features/chat/assistant-card-visuals.jsx::CardEmbed.<anonymous>.receive` | decisions | 25 | 29 |
| `src/cyrene/workbench/webui/frontend/features/layout/right-panel-resizer.jsx::WbColResizer` | lines | 139 | 142 |
