# 0.9.2.16 structural review

Reviewed bounded neighboring history pages, scroll restoration, generation checks and live/history separation across the existing transcript owners. Added hooks own history and sticking refs. The page.jsx attachment dependency simplification also renumbers later anonymous scopes; those reported scopes are existing callbacks, not newly added behavior. The corresponding measured scopes are recorded below. No global limit or checker is changed, and runtime behavior is not rewritten for structural validation.

| Scope | Metric | Previous | Reviewed |
| --- | --- | --- | --- |
| `src/cyrene/workbench/webui/frontend/features/chat/conversation.jsx` | module_lines | 2602 | 2607 |
| `src/cyrene/workbench/webui/frontend/features/chat/conversation.jsx::WbcMain` | decisions | 65 | 75 |
| `src/cyrene/workbench/webui/frontend/features/chat/conversation.jsx::WbcMain` | hooks | 33 | 35 |
| `src/cyrene/workbench/webui/frontend/features/chat/conversation.jsx::WbcMain.<anonymous>#6` | decisions | 20 | 36 |
| `src/cyrene/workbench/webui/frontend/features/chat/history-window.jsx::useHistoryWindow` | lines | 99 | 102 |
| `src/cyrene/workbench/webui/frontend/features/chat/history-window.jsx::useHistoryWindow` | decisions | 20 | 23 |
| `src/cyrene/workbench/webui/frontend/features/chat/history-window.jsx::useHistoryWindow.load` | decisions | 20 | 23 |
| `src/cyrene/workbench/webui/frontend/features/chat/page.jsx::WorkbenchChatPage.<anonymous>.<anonymous>#44` | decisions | 20 | 67 |
| `src/cyrene/workbench/webui/frontend/features/chat/page.jsx::WorkbenchChatPage.<anonymous>#60` | decisions | 20 | 49 |
| `src/cyrene/workbench/webui/frontend/features/chat/page.jsx::WorkbenchChatPage.<anonymous>#71` | decisions | 20 | 32 |
| `src/cyrene/workbench/webui/frontend/features/chat/split-pane.jsx::WbcChatSplit` | decisions | 47 | 48 |
| `src/cyrene/workbench/webui/frontend/features/chat/split-pane.jsx::WbcChatSplit` | hooks | 22 | 23 |
| `src/cyrene/workbench/webui/frontend/features/chat/split-pane.jsx::WbcSideAgentTab` | lines | 243 | 250 |
| `src/cyrene/workbench/webui/frontend/features/chat/split-pane.jsx::WbcSideAgentTab` | hooks | 15 | 17 |
| `src/cyrene/workbench/webui/frontend/features/shell/assistant-chat.jsx::AssistantChat` | lines | 125 | 128 |
| `src/cyrene/workbench/webui/frontend/features/shell/assistant-chat.jsx::AssistantChat` | hooks | 15 | 16 |
