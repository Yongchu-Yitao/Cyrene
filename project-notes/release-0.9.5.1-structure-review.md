# 0.9.5.1 structural review

Review thread completed before release preparation, covering token accounting, compaction decisions and browser bounds/occlusion races. Additional reviewed scope: context composition UI, pane drop geometry and picker consistency, plugin runtime observation, assets, scaffolds and audio. Preserve existing and new behavior; release preparation adds no local tests per user request. Exact reviewed structure increases are recorded below; global limits remain unchanged.

## Reviewed Python scopes

Exact additions implement token anchor matching, measured compaction thresholds, tool definition accounting and dynamic context inventory. Review completed for current model/tool identity and empty-tool invalidation.

- `src/cyrene/core/context/compaction.py::compact_messages`: decisions 23 → 24
- `src/cyrene/core/context/token_meter.py::find_anchor_candidate`: decisions 20 → 33
- `src/cyrene/core/session.py`: module_lines 5613 → 5683
- `src/cyrene/core/session.py::AgentSession._prepare_model_input`: lines 99 → 108
- `src/cyrene/core/session.py::AgentSession._compact_task_at_node`: decisions 35 → 36
- `src/cyrene/workbench/chat/conversation_context_service.py`: module_lines 2440 → 2730
- `src/cyrene/workbench/chat/conversation_context_service.py::AgentContextRepository._read_tree`: lines 198 → 221
- `src/cyrene/workbench/chat/conversation_context_service.py::AgentContextRepository._read_tree`: decisions 59 → 63
- `src/cyrene/workbench/chat/conversation_context_service.py::_tool_calls_layer`: lines 108 → 121
- `src/cyrene/workbench/chat/conversation_context_service.py::_tool_calls_layer`: decisions 31 → 34
- `src/cyrene/workbench/chat/conversation_context_service.py::_agent_system_prefix_layer`: lines 108 → 111
- `src/cyrene/workbench/chat/conversation_context_service.py::ConversationContextQueryService._dynamic_contexts_payload`: decisions 20 → 22
- `src/cyrene/workbench/chat/conversation_context_service.py::ConversationContextQueryService._agent_blocks`: lines 99 → 111

## Reviewed JavaScript scopes

Exact additions cover native browser transition cancellation/visibility guards, audio speech loading and cleanup, and localized context labels. No global budget or feature behavior changes for validation.

- electron/main.js::BrowserTabManager.settlePageViewport: decisions 20 → 21
- electron/main.js::BrowserTabManager._prepareBoundsFrame: lines 99 → 105
- electron/main.js::BrowserTabManager._prepareBoundsFrame: decisions 20 → 39
- electron/main.js::BrowserTabManager.setBounds: decisions 25 → 27
- src/cyrene/workbench/webui/frontend/platform/audio.jsx::speak: decisions 20 → 34
- src/cyrene/workbench/webui/frontend/shared/browser/viewport.jsx::ElectronBrowserViewportPanel.<anonymous>.onBrowserObscured: decisions 20 → 22
- src/cyrene/workbench/webui/frontend/shared/i18n/catalog-en.jsx: module_lines 4467 → 4521
- src/cyrene/workbench/webui/frontend/shared/i18n/catalog-zh.jsx: module_lines 4467 → 4521
