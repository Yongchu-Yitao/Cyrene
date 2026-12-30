# 0.9.5.0 structural review

Reviewed file viewer selection normalization, adapters, region capture and composer references; guidance and retry propagation; inline code editing and terminal input; PDF lifecycle, text-layer visibility and resize behavior; transcript handoff and pane swaps; settings and menu styling. New selection, code-block and viewer modules keep host resolution separate from presentation. Preserve all existing and new behavior while resolving validation failures. Exact reviewed scope increases follow; global budgets remain unchanged.

## Reviewed Python scopes

Reviewed exact additions for selection resolution and XML formatting, attachment provenance, guidance propagation, message persistence and terminal input. These preserve source-file isolation, public payload filtering and existing submission behavior.

- `src/cyrene/platform/attachments.py`: module_lines 1002 → 1032
- `src/cyrene/plugins/builtin/cyrene_code/terminal_routes.py::register_terminal_routes`: lines 108 → 116
- `src/cyrene/plugins/builtin/cyrene_guidance/service.py::GuidanceService.node_value`: decisions 22 → 23
- `src/cyrene/workbench/application/inbox.py`: module_lines 1983 → 1992
- `src/cyrene/workbench/application/inbox.py::read_workbench_guidance_records`: decisions 20 → 22
- `src/cyrene/workbench/chat/chat_application.py`: module_lines 1633 → 1637
- `src/cyrene/workbench/chat/chat_guidance_service.py::ChatGuidanceApplicationService.submit`: lines 115 → 138
- `src/cyrene/workbench/chat/viewer_selections.py::_resolve_selection_file`: decisions 20 → 33
- `src/cyrene/workbench/chat/viewer_selections.py::normalize_and_resolve_viewer_selections`: decisions 20 → 22
- `src/cyrene/workbench/chat/viewer_selections.py::viewer_selections_prompt_block`: decisions 20 → 24
- `src/cyrene/workbench/http/workbench/chat_routes/run_send_routes.py`: module_lines 1941 → 1991
- `src/cyrene/workbench/http/workbench/chat_routes/run_send_routes.py::_SendOperation`: methods 43 → 44
- `src/cyrene/workbench/http/workbench/chat_routes/run_send_routes.py::_SendOperation`: fields 34 → 35
- `src/cyrene/workbench/http/workbench/chat_routes/run_stream_routes.py::register_run_stream_routes`: lines 142 → 161
- `src/cyrene/workbench/http/workbench/chat_routes/send_input.py::append_user_message`: decisions 28 → 33

## Reviewed JavaScript scopes

Reviewed PDF lifecycle/resize subscriptions and cleanup, offscreen text-layer visibility, selection sanitation, build customization and transcript handoff state. Exact scope measurements only; no global budget increases or runtime changes for validation.

- src/cyrene/workbench/webui/build-jsx.mjs::build: lines 194 → 205
- src/cyrene/workbench/webui/build-jsx.mjs::build: decisions 25 → 27
- src/cyrene/workbench/webui/frontend/features/chat/transcript-resize.mjs::TranscriptResizeProtection: fields 25 → 27
- src/cyrene/workbench/webui/frontend/shared/pdf/bridge.jsx::<anonymous>: lines 365 → 696
- src/cyrene/workbench/webui/frontend/shared/pdf/bridge.jsx::<anonymous>.pdfjsSetupViewer: lines 99 → 219
- src/cyrene/workbench/webui/frontend/shared/pdf/bridge.jsx::<anonymous>.pdfjsSetupViewer: subscriptions 10 → 13
- src/cyrene/workbench/webui/frontend/shared/pdf/bridge.jsx::<anonymous>.pdfjsSetupViewer.syncOffscreenTextLayers: decisions 20 → 23
- src/cyrene/workbench/webui/frontend/shared/pdf/bridge.jsx::<anonymous>.pdfjsInstallSelectionSanitizer: lines 99 → 129
- src/cyrene/workbench/webui/frontend/shared/pdf/bridge.jsx::<anonymous>.pdfjsInstallSelectionSanitizer.sanitizePage: decisions 32 → 58
