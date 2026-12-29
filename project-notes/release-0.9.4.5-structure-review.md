# 0.9.4.5 structural review

Reviewed message editing/deletion with context pruning, shared file actions, trace presentation, voice ownership, reasoning effort and model error handling. Dedicated message, file-menu, trace and pruning modules retain focused ownership. Record only measured increases, without changing global thresholds or runtime behavior for validation.

| Scope | Metric | Before | After |
| --- | --- | --- | --- |
| `src/cyrene/plugins/builtin/cyrene_knowledge/routes.py::register_routes` | lines | 264 | 265 |
| `src/cyrene/plugins/model_router.py` | module_lines | 1124 | 1165 |
| `src/cyrene/plugins/model_router.py::route_model_call` | lines | 233 | 245 |
| `src/cyrene/plugins/model_router.py::route_model_call` | decisions | 41 | 45 |
| `src/cyrene/workbench/chat/run_timeline.py::RunTimeline._apply_tool` | decisions | 37 | 41 |
| `src/cyrene/workbench/core_adapter/conversation_runtime.py` | module_lines | 1649 | 1665 |
| `src/cyrene/workbench/core_adapter/conversation_runtime.py::ConversationRuntime.fork_context` | lines | 126 | 129 |
| `src/cyrene/workbench/core_adapter/conversation_runtime.py::ConversationRuntime.fork_context` | decisions | 34 | 38 |
| `src/cyrene/workbench/core_adapter/conversation_runtime.py::ConversationRuntime._open_bridge` | lines | 383 | 391 |
| `src/cyrene/workbench/core_adapter/conversation_runtime.py::ConversationRuntime._open_bridge` | decisions | 85 | 92 |
| `src/cyrene/workbench/core_adapter/conversation_runtime.py::ConversationRuntime._open_bridge._rebind_for_turn` | lines | 101 | 112 |
| `src/cyrene/workbench/core_adapter/conversation_runtime.py::ConversationRuntime._open_bridge._rebind_for_turn` | decisions | 31 | 38 |
| `src/cyrene/workbench/http/workbench/chat_routes/files.py::register_file_routes` | lines | 107 | 115 |
| `src/cyrene/workbench/http/workbench/chat_routes/fork_routes.py::_build_fork_chat` | lines | 99 | 122 |
| `src/cyrene/workbench/http/workbench/chat_routes/fork_routes.py::_build_fork_chat` | decisions | 30 | 44 |
| `src/cyrene/workbench/http/workbench/chat_routes/message_routes.py::expand_delete_indices` | decisions | 20 | 39 |
| `src/cyrene/workbench/http/workbench/chat_routes/message_routes.py::register_message_routes` | lines | 99 | 167 |
| `src/cyrene/workbench/http/workbench/chat_routes/message_routes.py::register_message_routes.api_workbench_delete_chat_messages` | decisions | 20 | 21 |
| `src/cyrene/workbench/http/workbench/file_actions.py::WorkbenchFileResolver._resolve_by_url` | decisions | 20 | 31 |
| `src/cyrene/workbench/http/workbench/file_actions.py::WorkbenchFileResolver.resolve` | lines | 99 | 114 |
| `src/cyrene/workbench/http/workbench/file_actions.py::WorkbenchFileResolver.resolve` | decisions | 20 | 56 |
| `src/cyrene/workbench/http/workbench/file_actions.py::register_file_action_routes` | lines | 99 | 216 |

Reviewed JavaScript scope changes:

- `src/cyrene/workbench/webui/frontend/features/chat/conversation.jsx::WbcMain.<anonymous>#10`: lines 99 → 100.

Latest pane-split continuity changes reviewed; width transitions preserve prior geometry and reduced-motion behavior.

Reviewed pane-swap transitions: stable card identities, scoped snapshots, cleanup, synchronous fallback and reduced-motion handling.

Reviewed continuous utterance streaming, cancellation/fallback, playback scheduling, pending-run synchronization and coordinated card/divider/docked-panel transitions. Existing feature owners retained; only exact scope growth is recorded.
- `src/cyrene/plugins/builtin/cyrene_duplex/audio_floor.py::AudioFloorManager`: methods 25 → 29.
- `src/cyrene/plugins/builtin/cyrene_duplex/coordinator.py::DuplexCoordinator.admit_input`: decisions 20 → 22.
- `src/cyrene/plugins/builtin/cyrene_voice/deepseek.py::stream_tts_async`: decisions 20 → 27.
- `src/cyrene/plugins/builtin/cyrene_voice/engine.py`: module_lines 1000 → 1046.
- `src/cyrene/plugins/model_router.py`: module_lines 1165 → 1168.

Reviewed conversation-panel metrics, hover linking, copyable IDs, resource visuals, split dock and animated presence. Existing panel ownership is retained with a focused UI helper module.
