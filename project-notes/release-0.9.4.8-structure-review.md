# 0.9.4.8 structural review

Reviewed permission question classification and rendering, resumed activity merging, browser surface motion and picker bounds, selection menu integration, mobile drawers and diff scrolling. Dedicated permission-card and browser-geometry modules retain separation between presentation and host operations. Preserve existing and new feature behavior during validation fixes. Record exact reviewed scope increases below; global budgets remain unchanged.

## Reviewed Python scopes

Exact increases implement persisted denial reviews, permission metadata projection, hidden transcript summaries and resumed activity deduplication. No global budget or feature changes were made to satisfy validation.

- `src/cyrene/core/plugin/permission_grants.py::permission_question`: decisions 22 → 26
- `src/cyrene/core/session.py`: module_lines 5558 → 5613
- `src/cyrene/core/session.py::AgentSession._answer`: lines 118 → 186
- `src/cyrene/core/session.py::AgentSession._answer`: decisions 42 → 65
- `src/cyrene/core/session.py::AgentSession._answer`: nesting 5 → 7
- `src/cyrene/plugins/builtin/cyrene_goal/service.py`: module_lines 1311 → 1312
- `src/cyrene/plugins/builtin/cyrene_goal/service.py::ConversationGoalService._persist_runtime_result`: decisions 20 → 21
- `src/cyrene/workbench/chat/chat_application.py`: module_lines 1586 → 1633
- `src/cyrene/workbench/chat/chat_application.py::_merge_resumed_trace_entries`: decisions 20 → 25
- `src/cyrene/workbench/chat/chat_application.py::_drop_covered_legacy_activity_cards`: decisions 20 → 25
- `src/cyrene/workbench/chat/chat_application.py::_drop_covered_legacy_activity_cards`: nesting 5 → 6
- `src/cyrene/workbench/chat/run_timeline.py::RunTimeline._apply_tool`: decisions 41 → 51
- `src/cyrene/workbench/core_adapter/bridge.py`: module_lines 1160 → 1174
- `src/cyrene/workbench/core_adapter/bridge.py::WorkbenchPendingQuestion.from_mapping`: decisions 20 → 25
- `src/cyrene/workbench/http/workbench/chat_routes/run_answer_routes.py::_AnswerOperation`: fields 36 → 37
- `src/cyrene/workbench/http/workbench/chat_routes/run_answer_routes.py::_AnswerOperation._prepare`: lines 99 → 100
- `src/cyrene/workbench/persistence/chat_repository.py::ChatRepository`: methods 28 → 29
- `src/cyrene/workbench/persistence/chat_repository.py::ChatRepository._chat_message_summary`: decisions 27 → 35
- `src/cyrene/workbench/sessions/session_view.py::build_pending_question`: decisions 20 → 23
