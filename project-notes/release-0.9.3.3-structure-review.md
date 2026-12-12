# 0.9.3.3 structural review

Reviewed resumed-call permission grants, hook-worker propagation, durable tool-result recovery, pending-question advancement, and full-access checks. Continuation stays in AgentSession, grants in PermissionGrants and context propagation in HookSet. Plugin-authoring checks use the same explicit run permission policy. Only the exact scoped increases below are recorded; global limits and checkers stay unchanged. No runtime behavior is rewritten to satisfy structural checks.

| Scope | Metric | Previous | Submitted |
| --- | --- | --- | --- |
| `src/cyrene/core/hook/registry.py` | module_lines | 1950 | 1954 |
| `src/cyrene/core/session.py` | module_lines | 5342 | 5423 |
| `src/cyrene/core/session.py::AgentSession` | methods | 138 | 141 |
| `src/cyrene/core/session.py::AgentSession._answer` | decisions | 39 | 42 |
| `src/cyrene/plugins/builtin/cyrene_plugin_development/tools.py` | module_lines | 1496 | 1499 |
| `src/cyrene/plugins/builtin/cyrene_plugin_development/tools.py::manage_plugin_source` | decisions | 37 | 38 |
| `src/cyrene/plugins/builtin/cyrene_plugin_development/tools.py::manage_hooks` | lines | 184 | 185 |
| `src/cyrene/plugins/builtin/cyrene_plugin_development/tools.py::manage_hooks` | decisions | 64 | 66 |
