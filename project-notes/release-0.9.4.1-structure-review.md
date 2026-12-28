# 0.9.4.1 structural review

Reviewed the work-device task creation fix and assistant response guidance since 0.9.4.0. The existing RemoteAwareHost remains responsible for selecting local or remote execution. Its create method now forwards executor, external-assistant configuration and permission settings to the local host, retains supported remote metadata, and explicitly rejects external execution on remote work devices. Regression coverage includes local built-in, local external and remote task creation. No runtime behavior was changed to satisfy checks.

All reviewed changes remain within existing structural budgets; no baseline changes are required.

Also reviewed expanded Boost and session-message limits, external-commander schema alignment, and Boost-card marquee and overflow styles. These changes keep their existing owners; no global limits or runtime behavior were altered for validation.
