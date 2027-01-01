# 0.9.5.3 structural review

This release includes the completed local review and its seven follow-up fixes. Reviewed skill persistence and extraction (scope visibility, bounded/redacted trajectories, actual source rounds, attached-file validation), discussion broadcast/retry idempotence, and idle model coordination. Additional growth belongs to leased context routers, bounded database pools, idle worker cleanup, lazy resource loading, and retained guidance on original rounds.

Preserve application behavior while preparing the release. Record only exact measured scope growth below; global limits and structure checks remain enabled. WebUI structure budgets pass without expansion. Full Python, WebUI, Electron, Android version, lint and structure validation are required before release.

## Reviewed Python scopes

- `src/cyrene/core/context/router.py`: module_lines 1017 → 1072
- `src/cyrene/core/context/router.py::ContextStoreRouter`: methods 44 → 45
- `src/cyrene/core/session.py`: module_lines 5683 → 5688
- `src/cyrene/platform/dynamic_executor.py::DynamicThreadPoolExecutor._worker_loop`: nesting 5 → 6
- `src/cyrene/plugins/builtin/cyrene_browser/user_events.py::sanitize_browser_capture`: decisions 20 → 22
- `src/cyrene/plugins/builtin/cyrene_browser/user_events.py::browser_event_learning_fields`: decisions 20 → 21
- `src/cyrene/plugins/builtin/cyrene_browser/user_events.py::browser_event_learning_fields`: nesting 5 → 6
- `src/cyrene/plugins/builtin/cyrene_knowledge/local_models.py::status`: decisions 20 → 27
- `src/cyrene/plugins/builtin/cyrene_knowledge/local_models.py::status`: nesting 8 → 9
- `src/cyrene/plugins/builtin/cyrene_knowledge/local_onnx.py::_embed_sync`: nesting 7 → 8
- `src/cyrene/plugins/builtin/cyrene_knowledge/store.py`: module_lines 2024 → 2030
- `src/cyrene/plugins/builtin/cyrene_office/_shared.py`: module_lines 1137 → 1154
- `src/cyrene/plugins/builtin/cyrene_remote/commands.py`: module_lines 2907 → 2919
- `src/cyrene/plugins/builtin/cyrene_skills/distiller.py::_rounds_from_context_nodes`: lines 99 → 124
- `src/cyrene/plugins/builtin/cyrene_skills/distiller.py::_rounds_from_context_nodes`: decisions 20 → 62
- `src/cyrene/plugins/builtin/cyrene_skills/distiller.py::_rounds_from_context_nodes`: nesting 5 → 6
- `src/cyrene/plugins/builtin/cyrene_skills/distiller.py::_rounds_from_chat_document`: decisions 20 → 46
- `src/cyrene/plugins/builtin/cyrene_skills/distiller.py::_pack_rounds_for_prompt`: nesting 5 → 6
- `src/cyrene/plugins/builtin/cyrene_skills/distiller.py::SkillDistiller.generate_draft`: lines 99 → 213
- `src/cyrene/plugins/builtin/cyrene_skills/distiller.py::SkillDistiller.generate_draft`: decisions 20 → 69
- `src/cyrene/plugins/builtin/cyrene_skills/routes.py::register_skill_learning_routes`: lines 99 → 186
- `src/cyrene/plugins/builtin/cyrene_skills/save_skill.py::_tool_save_skill`: decisions 20 → 23
- `src/cyrene/plugins/builtin/cyrene_skills/skills.py`: module_lines 1000 → 1585
- `src/cyrene/plugins/builtin/cyrene_skills/skills.py::skill_payload_from_record`: decisions 20 → 21
- `src/cyrene/plugins/builtin/cyrene_skills/skills.py::install_skill_from_path`: lines 216 → 239
- `src/cyrene/plugins/builtin/cyrene_skills/skills.py::install_skill_from_path`: decisions 56 → 63
- `src/cyrene/plugins/builtin/cyrene_skills/skills.py::save_managed_skill`: lines 99 → 266
- `src/cyrene/plugins/builtin/cyrene_skills/skills.py::save_managed_skill`: decisions 20 → 76
- `src/cyrene/plugins/builtin/cyrene_skills/skills.py::read_managed_skill_bundle`: decisions 20 → 22
- `src/cyrene/plugins/builtin/cyrene_skills/skills.py::update_managed_skill`: decisions 20 → 31
- `src/cyrene/plugins/builtin/cyrene_subagent/manager.py`: module_lines 2049 → 2179
- `src/cyrene/plugins/builtin/cyrene_subagent/manager.py::SubagentManager`: methods 51 → 53
- `src/cyrene/plugins/builtin/cyrene_subagent/manager.py::SubagentManager.mode_context`: lines 110 → 137
- `src/cyrene/plugins/builtin/cyrene_subagent/manager.py::SubagentManager.send`: lines 180 → 185
- `src/cyrene/plugins/builtin/cyrene_subagent/manager.py::SubagentManager.send`: decisions 47 → 57
- `src/cyrene/plugins/builtin/cyrene_subagent/manager.py::SubagentManager.send_user_discussion_message`: lines 146 → 151
- `src/cyrene/plugins/builtin/cyrene_subagent/manager.py::SubagentManager.send_user_discussion_message`: decisions 34 → 40
- `src/cyrene/plugins/builtin/cyrene_voice/engine.py`: module_lines 1046 → 1082
- `src/cyrene/workbench/chat/chat_application.py`: module_lines 1637 → 1638
- `src/cyrene/workbench/chat/chat_service.py::ChatService.dispatch_shell_wake_run`: lines 373 → 374
- `src/cyrene/workbench/chat/chat_service.py::ChatService.dispatch_shell_wake_run.runner`: lines 204 → 205
- `src/cyrene/workbench/chat/conversation_context_service.py`: module_lines 2890 → 2931
- `src/cyrene/workbench/chat/conversation_context_service.py::_lease_router`: lines 99 → 109
- `src/cyrene/workbench/chat/conversation_context_service.py::_lease_router`: decisions 20 → 33
- `src/cyrene/workbench/core_adapter/conversation_runtime.py`: module_lines 1665 → 1685
- `src/cyrene/workbench/core_adapter/conversation_runtime.py::ConversationRuntime._own_bridge`: lines 215 → 232
- `src/cyrene/workbench/core_adapter/conversation_runtime.py::ConversationRuntime._own_bridge`: decisions 66 → 74
- `src/cyrene/workbench/http/workbench/file_actions.py::_attach_macos_icons`: nesting 5 → 6
- `src/cyrene/workbench/persistence/schema.py::_ensure_schema_key`: nesting 5 → 6
- `src/cyrene/workbench/webui/server.py::create_app`: lines 116 → 120

## Final local validation

- Full Python suite: 4,492 passed, 3 skipped; thread warnings treated as errors.
- WebUI suite: 693 passed. Electron suite: 196 passed.
- Android buildSrc version tests: passed.
- Python lint, compilation and structure checks: passed.
- JavaScript structure and complexity checks, frontend build and patch formatting: passed.
- Validation fixes retain feature behavior: test harnesses import the real LRU implementation; source contracts reflect bounded inactive caches and terminal reuse; removed skill caller fixture follows the new skill workflow; plugin descriptions match source and missing UI labels are localized.
- Fixed concurrent tool-result persistence by serializing cleanup and writes; deterministic regression coverage protects an in-progress writer's temporary directory.
