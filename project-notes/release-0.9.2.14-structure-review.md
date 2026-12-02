# 0.9.2.14 structural review

Reviewed the submitted intermediate-reply propagation through protocol, bridge and timeline; card visibility/read timestamps; live-stream polling guards; and chat-scoped context usage. These changes remain in their existing owners. The additional branches distinguish completed final replies, ongoing progress, reconnects and pending questions. Card refs hold visibility targets and last-read timestamps without changing draft/submission ownership.

Only measured scoped growth is accepted below. Global limits and checkers remain unchanged. Runtime behavior is not rewritten to satisfy structure checks. Consolidated release tests validate the integrated behavior.

| Scope | Metric | Previous | Reviewed |
| --- | --- | --- | --- |
| `src/cyrene/model/protocol_adapters.py` | module_lines | 1473 | 1476 |
| `src/cyrene/model/protocol_adapters.py::handle_stream` | decisions | 34 | 36 |
| `src/cyrene/plugins/builtin/cyrene_cards/application.py::setup_application` | lines | 114 | 115 |
| `src/cyrene/workbench/chat/run_timeline.py::RunTimeline.apply` | lines | 138 | 140 |
| `src/cyrene/workbench/chat/run_timeline.py::RunTimeline.apply` | decisions | 88 | 89 |
| `src/cyrene/workbench/core_adapter/bridge.py` | module_lines | 1140 | 1143 |
| `src/cyrene/workbench/webui/frontend/features/chat/assistant-cards.jsx::useAssistantCard` | hooks | 15 | 17 |
| `src/cyrene/workbench/webui/frontend/features/chat/context-indicator.jsx::WbcComposerContextIndicator` | decisions | 22 | 23 |
| `src/cyrene/workbench/webui/frontend/features/chat/runtime-timeline.jsx::wbcProjectTranscript` | decisions | 20 | 32 |
| `src/cyrene/workbench/webui/frontend/features/shell/assistant-chat.jsx::observeAssistantChatSync` | lines | 99 | 105 |
| `src/cyrene/workbench/webui/frontend/features/shell/assistant-chat.jsx::observeAssistantChatSync.refresh` | decisions | 20 | 24 |
