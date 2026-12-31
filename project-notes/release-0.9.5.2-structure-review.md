# 0.9.5.2 structural review

Reviewed subagent discussion delivery, batching, completion and follow-up lifecycle; dedicated subagent UI; navigation index and paginated jumps; native attachment selection/upload with sender binding and expiry; composer targeting and preview controls. Preserve existing and new feature behavior. The user requested full local validation for this release; Python, WebUI, Electron and Android checks run together after implementation is complete. Record exact reviewed scope growth below without changing global limits.

## Reviewed Python scopes

Exact additions implement discussion input routing, lifecycle continuation, result batching, richer member projection and a filtered history navigation index. Reviewed cancellation, terminal states and generation-aware reads.

- `src/cyrene/plugins/builtin/cyrene_subagent/manager.py`: module_lines 1842 → 2049
- `src/cyrene/plugins/builtin/cyrene_subagent/manager.py::SubagentManager`: methods 48 → 51
- `src/cyrene/plugins/builtin/cyrene_subagent/manager.py::SubagentManager.mode_context`: lines 108 → 110
- `src/cyrene/plugins/builtin/cyrene_subagent/manager.py::SubagentManager.send`: lines 179 → 180
- `src/cyrene/plugins/builtin/cyrene_subagent/manager.py::SubagentManager.send_user_discussion_message`: lines 99 → 146
- `src/cyrene/plugins/builtin/cyrene_subagent/manager.py::SubagentManager.send_user_discussion_message`: decisions 20 → 34
- `src/cyrene/plugins/builtin/cyrene_subagent/manager.py::SubagentManager._deliver_inbox`: decisions 22 → 25
- `src/cyrene/plugins/builtin/cyrene_subagent/manager.py::SubagentManager._drive_loop`: decisions 20 → 27
- `src/cyrene/workbench/chat/chat_repository.py::ChatRepository`: methods 32 → 33
- `src/cyrene/workbench/chat/chat_runs.py`: module_lines 2351 → 2358
- `src/cyrene/workbench/chat/chat_runs.py::ChatRun._publish_one`: lines 108 → 118
- `src/cyrene/workbench/chat/chat_runs.py::ChatRun._publish_one`: decisions 41 → 42
- `src/cyrene/workbench/chat/conversation_context_service.py`: module_lines 2730 → 2890
- `src/cyrene/workbench/chat/conversation_context_service.py::ConversationContextQueryService.subagents`: lines 99 → 219
- `src/cyrene/workbench/chat/conversation_context_service.py::ConversationContextQueryService.subagents`: decisions 50 → 86
- `src/cyrene/workbench/chat/conversation_context_service.py::ConversationContextQueryService.subagents._project_agent`: decisions 20 → 21
- `src/cyrene/workbench/persistence/history_window.py::chat_navigation`: decisions 20 → 29

## Reviewed JavaScript scopes

Exact additions implement discussion/member/execution UI with explicit status handling and localized labels, pane integration and transcript navigation. No global budget or feature behavior changes for validation.

- src/cyrene/workbench/webui/frontend/features/chat/context-panel.jsx::WbcDetachedPaneApp: lines 336 → 346
- src/cyrene/workbench/webui/frontend/features/chat/conversation.jsx::WbcConversationMessages: decisions 24 → 29
- src/cyrene/workbench/webui/frontend/features/chat/subagents-ui.jsx::wbcSubagentSummaryModel: decisions 20 → 39
- src/cyrene/workbench/webui/frontend/features/chat/subagents-ui.jsx::WbcSubagentsInlineCard: lines 99 → 183
- src/cyrene/workbench/webui/frontend/features/chat/subagents-ui.jsx::WbcSubagentsInlineCard: decisions 20 → 81
- src/cyrene/workbench/webui/frontend/features/chat/subagents-ui.jsx::WbcSubagentsInlineCard.<anonymous>#7: decisions 20 → 24
- src/cyrene/workbench/webui/frontend/features/chat/subagents-ui.jsx::WbcSubagentsTab: lines 99 → 314
- src/cyrene/workbench/webui/frontend/features/chat/subagents-ui.jsx::WbcSubagentsTab: decisions 20 → 67
- src/cyrene/workbench/webui/frontend/features/chat/subagents-ui.jsx::WbcSubagentsTab: hooks 15 → 16
- src/cyrene/workbench/webui/frontend/features/chat/subagents-ui.jsx::WbcSubagentPaneHeader: decisions 20 → 31
- src/cyrene/workbench/webui/frontend/features/chat/subagents-ui.jsx::WbcSubagentMemberList.<anonymous>: decisions 20 → 43
- src/cyrene/workbench/webui/frontend/features/chat/subagents-ui.jsx::WbcSubagentStream: decisions 20 → 23
- src/cyrene/workbench/webui/frontend/features/chat/subagents-ui.jsx::WbcSubagentBubble: decisions 20 → 52
- src/cyrene/workbench/webui/frontend/shared/i18n/catalog-en.jsx: module_lines 4521 → 4559
- src/cyrene/workbench/webui/frontend/shared/i18n/catalog-zh.jsx: module_lines 4521 → 4559

## Local validation

Full Python suite: 4485 passed, 3 skipped. WebUI: 681 passed. Electron: 195 passed. Android buildSrc tests, Python lint/structure, JavaScript structure, patch formatting and built WebUI browser-load smoke passed. Updated existing contracts for subagent projection and navigation, and synchronized English/Chinese tool descriptions; no behavior removed for validation.
