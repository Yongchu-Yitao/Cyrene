# 0.9.2.12 structural review

The submitted history-window, incremental context storage and append-persistence
changes retain their owning modules. New task_path, task_storage, turn_reads,
chat_append, history_window and frontend history-window modules isolate the new
read/write responsibilities. Existing session lifecycle and publication branches
retain pending questions, durable receipts and reset boundaries. Input-validation
branches stay at each tool's argument boundary. Citation selection remains in the
card projection with turn/run checks; translations stay in their language catalogs.

Only the measured scoped growth below is reviewed. No global limit, checker,
plugin boundary or unrelated budget is relaxed. No runtime behavior is altered
to satisfy validation. Full release validation checks the integrated behavior.

| Scope | Metric | Previous budget | Reviewed |
| --- | --- | --- | --- |
| `src/cyrene/core/context/body.py::sync_bodies` | decisions | 20 | 21 |
| `src/cyrene/core/context/schema.py::ensure_tree_schema` | lines | 99 | 106 |
| `src/cyrene/core/context/store.py` | module_lines | 1088 | 1109 |
| `src/cyrene/core/context/task_path.py::visible_suffix` | decisions | 20 | 25 |
| `src/cyrene/core/context/tasks.py::TaskContexts.initialize` | decisions | 20 | 23 |
| `src/cyrene/core/hook/registry.py` | module_lines | 1705 | 1710 |
| `src/cyrene/core/hook/registry.py::HookSet._worker_main` | lines | 118 | 121 |
| `src/cyrene/core/session.py` | module_lines | 5081 | 5086 |
| `src/cyrene/core/session.py::AgentSession` | methods | 130 | 131 |
| `src/cyrene/core/session.py::AgentSession` | fields | 48 | 49 |
| `src/cyrene/core/session.py::AgentSession.submit` | lines | 120 | 122 |
| `src/cyrene/plugins/builtin/cyrene_browser/browser_upload_files.py::_tool_browser_upload_files` | lines | 231 | 235 |
| `src/cyrene/plugins/builtin/cyrene_browser/browser_upload_files.py::_tool_browser_upload_files` | decisions | 56 | 58 |
| `src/cyrene/plugins/builtin/cyrene_cards/application.py::setup_application` | lines | 108 | 114 |
| `src/cyrene/plugins/builtin/cyrene_media/start_media_generation.py::_tool_start_media_generation` | lines | 159 | 161 |
| `src/cyrene/plugins/builtin/cyrene_media/start_media_generation.py::_tool_start_media_generation` | decisions | 32 | 33 |
| `src/cyrene/plugins/builtin/cyrene_subagent/manager.py::SubagentManager.spawn` | lines | 142 | 145 |
| `src/cyrene/workbench/chat/chat_repository.py::ChatRepository` | methods | 25 | 29 |
| `src/cyrene/workbench/chat/conversation_context_service.py` | module_lines | 2071 | 2109 |
| `src/cyrene/workbench/core_adapter/bridge.py` | module_lines | 1123 | 1140 |
| `src/cyrene/workbench/core_adapter/conversation_runtime.py::ConversationRuntime._open_bridge` | lines | 173 | 175 |
| `src/cyrene/workbench/core_adapter/conversation_runtime.py::ConversationRuntime.drain_commit_outbox.operate` | nesting | 5 | 6 |
| `src/cyrene/workbench/http/workbench/chat_routes/run_send_routes.py` | module_lines | 1620 | 1631 |
| `src/cyrene/workbench/http/workbench/chat_routes/run_send_routes.py::_SendOperation._load_chat` | lines | 120 | 125 |
| `src/cyrene/workbench/http/workbench/chat_routes/run_send_routes.py::_SendOperation._load_chat` | decisions | 39 | 44 |
| `src/cyrene/workbench/http/workbench/chat_routes/run_stream_routes.py::register_run_stream_routes` | lines | 138 | 141 |
| `src/cyrene/workbench/webui/frontend/features/chat/assistant-card-model.mjs::projectInlineCards.<anonymous>.<anonymous>#2` | decisions | 20 | 28 |
| `src/cyrene/workbench/webui/frontend/features/chat/markdown-card-references.mjs::markdownCardParts` | decisions | 28 | 33 |
| `src/cyrene/workbench/webui/frontend/shared/i18n/catalog-en.jsx` | module_lines | 4461 | 4464 |
| `src/cyrene/workbench/webui/frontend/shared/i18n/catalog-zh.jsx` | module_lines | 4461 | 4464 |
