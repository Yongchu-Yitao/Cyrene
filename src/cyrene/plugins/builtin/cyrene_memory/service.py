"""Session-scoped memory service and lifecycle Hooks for the memory pack."""

from __future__ import annotations

import asyncio
import concurrent.futures
import copy
import json
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cyrene.core.hook import (
    CONTEXT_USED,
    CONVERSATION_TURN_COMMITTED,
    SESSION_END,
    SESSION_START,
    STOP,
    TURN_START,
    ContextUsed,
    HookEvent,
    with_hook_prefilter,
)
from cyrene.core.context.projection import (
    project_model_messages,
)
from cyrene.core.plugin import PluginContext, PluginSetupContext
from cyrene.localization import app_language, localized
from .definitions import MEMORY_TOOL_NAMES

MEMORY_SERVICE_ID = "memory.v1"

logger = logging.getLogger(__name__)


def _run_data(data: Mapping[str, Any]) -> dict[str, Any]:
    raw = data.get("run_context")
    return dict(raw) if isinstance(raw, Mapping) else {}


def _bool(data: Mapping[str, Any], run_data: Mapping[str, Any], name: str, default: bool) -> bool:
    value = data.get(name, run_data.get(name))
    return default if value is None else bool(value)


@dataclass(slots=True)
class MemoryService:
    workspace: Path | None
    tree: Any
    tree_id: str
    data: Mapping[str, Any]
    model_gateway: Any = None
    agent_id: str = "main"
    parent_agent_id: str = ""
    _project_id: str | None = None
    _context_threshold: int = 0
    _background: set[Any] = field(default_factory=set, repr=False)

    @classmethod
    def from_setup(cls, context: PluginSetupContext) -> "MemoryService":
        return cls(
            workspace=context.workspace,
            tree=context.tree,
            tree_id=context.tree_id,
            data=dict(context.data),
            model_gateway=context.services.get("model"),
            agent_id=context.agent_id,
            parent_agent_id=context.parent_agent_id,
        )

    @classmethod
    def from_plugin_context(cls, context: PluginContext) -> "MemoryService":
        data = dict(context.data)
        run_data = _run_data(data)
        return cls(
            workspace=context.workspace,
            tree=context.tree,
            tree_id=str(context.tree_id or data.get("session_id") or ""),
            data=data,
            model_gateway=context.services.get("model"),
            agent_id=str(data.get("agent_id") or run_data.get("agent_id") or "main"),
            parent_agent_id=str(data.get("parent_agent_id") or ""),
        )

    @property
    def run_data(self) -> dict[str, Any]:
        return _run_data(self.data)

    @property
    def session_id(self) -> str:
        return str(self.data.get("session_id") or self.run_data.get("session_id") or self.tree_id or "").strip()

    @property
    def db_path(self) -> str:
        return str(self.data.get("db_path") or "").strip()

    @property
    def project_id(self) -> str | None:
        if self._project_id is not None:
            return self._project_id or None
        explicit = str(self.data.get("project_id") or self.run_data.get("project_id") or "").strip()
        if explicit:
            self._project_id = explicit
            return explicit
        resolved = ""
        if self.session_id:
            try:
                from cyrene.workbench.sessions import context as workbench_context

                if self.db_path:
                    workbench_context.configure_store(self.db_path)
                value = workbench_context.resolve_workbench_project_id_for_session(self.session_id)
                resolved = str(value or "").strip()
            except Exception:
                logger.debug("Could not resolve project memory scope", exc_info=True)
        self._project_id = resolved
        return resolved or None

    @property
    def is_main(self) -> bool:
        return self.agent_id == "main"

    @property
    def memory_write_enabled(self) -> bool:
        return _bool(self.data, self.run_data, "memory_write_enabled", self.is_main)

    @property
    def memory_archive_enabled(self) -> bool:
        return self.is_main and _bool(
            self.data, self.run_data, "memory_archive_enabled", True
        )

    @property
    def language(self) -> str:
        run_data = self.run_data
        return app_language(
            self.data.get("language")
            or run_data.get("language")
            or run_data.get("app_language")
        )

    def configure_stores(self) -> None:
        if not self.db_path:
            return
        from . import project_memory, structured

        structured.configure_store(self.db_path)
        project_memory.configure_store(self.db_path)

    def context_block(self) -> str:
        """Render the stable memory snapshot used by one conversation epoch."""

        parts: list[str] = []
        run_data = self.run_data
        language = self.language
        personal_assistant = self.data.get("personal_assistant") is True
        include_trigger = self.is_main and _bool(
            self.data, run_data, "memory_trigger_enabled", True,
        )
        include_short_term = _bool(
            self.data,
            run_data,
            "memory_short_term_enabled",
            True,
        )
        include_project = _bool(
            self.data,
            run_data,
            "memory_project_enabled",
            True,
        )
        raw_snapshot = self.data.get("project_memory_snapshot")
        snapshot = (
            copy.deepcopy(dict(raw_snapshot))
            if isinstance(raw_snapshot, Mapping)
            else None
        )
        if include_short_term and snapshot is not None and "shortTermContext" in snapshot:
            short = str(snapshot.get("shortTermContext") or "").strip()
            if short:
                parts.append(short)
        elif include_short_term:
            try:
                from .short_term import get_context

                short = get_context(
                    max_chars=2500,
                    header=localized(
                        "[Short-term cross-session memory:]",
                        "[跨会话短期记忆：]",
                        language=language,
                    ),
                ).strip()
                if short:
                    parts.append(short)
            except Exception:
                logger.exception("Failed to render short-term memory")

        # Assistant delegation does not depend on project memory being enabled
        # or on a project snapshot existing.
        if personal_assistant and include_trigger:
            from .project_memory import build_memory_trigger_prompt

            parts.append(build_memory_trigger_prompt(personal_assistant=True, language=language))

        project_id = self.project_id
        if project_id and include_project:
            self.configure_stores()
            if snapshot is not None and "structuredContext" in snapshot:
                structured = str(snapshot.get("structuredContext") or "").strip()
                if structured:
                    parts.append(structured)
            else:
                try:
                    from .structured import render_memory_for_injection

                    structured = render_memory_for_injection(
                        project_id,
                        limit=20,
                        max_chars=2400,
                        header=localized(
                            "Project durable memories:",
                            "项目持久记忆：",
                            language=language,
                        ),
                        language=language,
                    ).strip()
                    if structured:
                        parts.append(structured)
                except Exception:
                    logger.exception("Failed to render structured project memory")
            try:
                from .project_memory import (
                    build_main_agent_suffix,
                )

                prompt = build_main_agent_suffix(
                    snapshot,
                    include_trigger=include_trigger and not personal_assistant,
                    language=language,
                ).strip()
                if prompt:
                    parts.append(prompt)
            except Exception:
                logger.exception("Failed to render project-memory prompt")
        if not parts:
            return ""
        attribution = localized(
            "[Memory provenance: Shared history, not the current conversation transcript; "
            "do not invent a speaker or conversation.]",
            "[记忆来源说明：共享历史，不是当前对话记录；不要猜测记录者或来源对话。]",
            language=language,
        )
        return "\n\n".join([attribution, *parts]).strip()

    def _path(self, node_id: str) -> tuple[Any, ...]:
        if self.tree is None or not self.tree_id or not node_id:
            return ()
        try:
            return tuple(self.tree.get_path(self.tree_id, node_id))
        except Exception:
            logger.debug("Could not read memory lifecycle path", exc_info=True)
            return ()

    def _node_value(self, node_id: str) -> dict[str, Any]:
        path = self._path(node_id)
        if not path or path[-1].id != node_id:
            return {}
        value = path[-1].value
        return dict(value) if isinstance(value, Mapping) else {}

    def messages(
        self,
        node_id: str,
        *,
        include_anchor: bool = True,
        path: tuple[Any, ...] | None = None,
    ) -> list[dict[str, Any]]:
        resolved_path = self._path(node_id) if path is None else path
        if not include_anchor and resolved_path and resolved_path[-1].id == node_id:
            resolved_path = resolved_path[:-1]
        return project_model_messages(resolved_path)

    def verified_evidence(
        self,
        node_id: str,
        *,
        max_chars: int = 6000,
        path: tuple[Any, ...] | None = None,
    ) -> str:
        names: dict[str, str] = {}
        blocks: list[str] = []
        used = 0
        for node in (self._path(node_id) if path is None else path):
            value = node.value if isinstance(node.value, Mapping) else {}
            if value.get("role") == "assistant":
                for call in value.get("tool_calls") or ():
                    if isinstance(call, Mapping):
                        names[str(call.get("id") or "")] = str(call.get("name") or "")
                continue
            if value.get("role") != "tool_results":
                continue
            for result in value.get("results") or ():
                if not isinstance(result, Mapping) or result.get("success") is not True:
                    continue
                call_id = str(result.get("call_id") or "")
                name = str(result.get("name") or names.get(call_id) or "").strip()
                if not name or name in MEMORY_TOOL_NAMES:
                    continue
                body = json.dumps(result.get("value"), ensure_ascii=False, default=str)
                block = f"[tool:{name} verified result]\n{body[:1600]}"
                if blocks and used + len(block) > max_chars:
                    return "\n\n".join(blocks)
                blocks.append(block)
                used += len(block)
        return "\n\n".join(blocks)[:max_chars]

    def _track(self, future: Any) -> None:
        if future is None:
            return
        self._background.add(future)

        def done(completed: Any) -> None:
            self._background.discard(completed)
            try:
                completed.result()
            except (asyncio.CancelledError, concurrent.futures.CancelledError):
                return
            except Exception:
                logger.debug("Memory background task failed", exc_info=True)

        future.add_done_callback(done)

    def _call_owner(self, callback: Callable[[], Any]) -> Any:
        caller = self.data.get("owner_call")
        return caller(callback) if callable(caller) else callback()

    async def on_session_start(self, event: HookEvent) -> dict[str, str]:
        context = self.context_block().strip()
        return {
            "context": context,
            "context_kind": "memory",
            "context_source": "cyrene_memory",
        } if context else {}

    def session_start_cache_fingerprint(self, _event: HookEvent) -> object:
        """Return only stable inputs that can change the mounted memory block."""

        raw = self.data.get("project_memory_snapshot")
        if isinstance(raw, Mapping) and {
            "shortTermContext",
            "structuredContext",
        }.issubset(raw):
            return {
                "language": self.language,
                "personal_assistant": self.data.get("personal_assistant") is True,
                "is_main": self.is_main,
                "project_id": self.project_id,
                "memory_trigger_enabled": _bool(
                    self.data,
                    self.run_data,
                    "memory_trigger_enabled",
                    True,
                ),
                "memory_short_term_enabled": _bool(
                    self.data,
                    self.run_data,
                    "memory_short_term_enabled",
                    True,
                ),
                "memory_project_enabled": _bool(
                    self.data,
                    self.run_data,
                    "memory_project_enabled",
                    True,
                ),
                "snapshot": {
                    key: raw.get(key)
                    for key in (
                        "prompt",
                        "shortTermContext",
                        "structuredContext",
                        "language",
                    )
                    if key in raw
                },
            }
        # Embedded/legacy hosts without a complete frozen snapshot still get
        # correctness: hash the exact block rather than teaching the kernel
        # how memory storage works.
        return self.context_block()

    async def on_turn_start(self, event: HookEvent) -> dict[str, str]:
        """Memory is not a work queue; proactive context comes from entities."""

        return {}

    async def on_context_used(self, event: HookEvent) -> None:
        usage = event.payload
        if not isinstance(usage, ContextUsed) or usage.usage_ratio <= 0:
            return
        reached = min(70, int(usage.usage_ratio * 100) // 5 * 5)
        if reached >= 10:
            self._context_threshold = max(self._context_threshold, reached)

    def _archive_completed_exchange(
        self,
        details: Mapping[str, Any],
        public_user: str,
        assistant_text: str,
        run_data: Mapping[str, Any],
    ) -> None:
        if not self.memory_archive_enabled or not self.session_id:
            return
        from .archive import archive_session_exchange

        archive_session_exchange(
            self.session_id,
            public_user,
            assistant_text,
            workspace_dir=self.workspace,
            session_title=str(self.data.get("session_title") or ""),
            round_id=str(details.get("run_id") or ""),
            turn_id=str(
                details.get("turn_id")
                or (
                    details.get("metadata")
                    if isinstance(details.get("metadata"), Mapping)
                    else {}
                ).get("turn_id")
                or ""
            ),
            language=self.language,
        )

    def _persist_learning_snapshot(
        self,
        messages: list[dict[str, Any]],
        assistant_node_id: str,
        run_id: str,
        anchor_value: Mapping[str, Any],
        details: Mapping[str, Any],
    ) -> dict[str, Any]:
        self.configure_stores()
        from .project_memory import persist_tree_context_snapshot

        return persist_tree_context_snapshot(
            self.session_id,
            str(self.project_id or ""),
            messages,
            tree_id=self.tree_id,
            tree_node_id=assistant_node_id,
            completed_turn_count=int(
                details.get("completed_turn_count")
                or self.data.get("completed_turn_count")
                or 0
            ),
            round_id=run_id,
            turn_id=str(details.get("turn_id") or ""),
            model={
                "id": str(anchor_value.get("model") or details.get("model") or ""),
                **(
                    dict(anchor_value.get("model_identity") or {})
                    if isinstance(anchor_value.get("model_identity"), Mapping)
                    else {}
                ),
            },
            language=self.language,
        )

    async def on_session_end(self, event: HookEvent) -> None:
        """SessionEnd is computational only; public side effects wait for commit."""

        return None

    def _committed_learning_context(
        self,
        details: Mapping[str, Any],
        public_user: str,
        assistant_node_id: str,
        *,
        path: tuple[Any, ...] | None = None,
    ) -> tuple[list[dict[str, Any]], str, str, dict[str, Any], str, str, tuple[Any, ...]] | None:
        metadata = details.get("metadata")
        metadata = metadata if isinstance(metadata, Mapping) else {}
        turn_id = str(details.get("turn_id") or metadata.get("turn_id") or "")
        resolved_path = self._path(assistant_node_id) if path is None else path
        # Peer statements must not become user facts, including mixed guidance
        # turns whose original input was genuinely human-authored.
        if any(
            isinstance(node.value, Mapping)
            and isinstance(node.value.get("metadata"), Mapping)
            and (node.value["metadata"].get("agent_originated")
                 or node.value["metadata"].get("contains_agent_messages"))
            and str(node.value.get("run_id") or "") == str(details.get("run_id") or "")
            for node in resolved_path
        ):
            return None
        anchor = (
            resolved_path[-1]
            if resolved_path and resolved_path[-1].id == assistant_node_id
            else None
        )
        anchor_value = (
            dict(anchor.value)
            if anchor is not None and isinstance(anchor.value, Mapping)
            else {}
        )
        run_id = str(anchor_value.get("run_id") or details.get("run_id") or "")
        tree_user = next(
            (
                node
                for node in reversed(resolved_path[:-1])
                if isinstance(node.value, Mapping)
                and node.value.get("role") == "user"
                and str(node.value.get("run_id") or "") == run_id
            ),
            None,
        )
        tree_user_text = str(
            tree_user.value.get("content")
            if tree_user is not None and isinstance(tree_user.value, Mapping)
            else public_user
        ).strip()
        if (
            not self.is_main
            or not self.project_id
            or anchor is None
            or not turn_id
        ):
            return None
        messages = self.messages(assistant_node_id, path=resolved_path)
        return (
            messages,
            turn_id,
            run_id,
            anchor_value,
            tree_user_text,
            str(anchor_value.get("content") or "").strip(),
            resolved_path,
        )

    def _supersede_committed_learning(self, turn_id: str, run_id: str) -> tuple[int, int]:
        from .project_memory import supersede_turn_learning
        from .structured import supersede_conversation_turn

        structured = supersede_conversation_turn(
            self.project_id,
            session_id=self.session_id,
            turn_id=turn_id,
            replacement_run_id=run_id,
        )
        project = supersede_turn_learning(
            self.project_id,
            chat_id=self.session_id,
            turn_id=turn_id,
            replacement_run_id=run_id,
        )
        return structured, project

    def _record_diagnostic(self, status: str, reason: str, stage: str) -> None:
        try:
            from cyrene.workbench.persistence.store import write_document
            if self.db_path and self.session_id:
                write_document(self.db_path, "memory_pipeline:" + self.session_id,
                               {"status": status, "reason": reason, "stage": stage}, dict)
        except Exception:
            logger.debug("Could not persist memory diagnostic state", exc_info=True)

    async def on_conversation_turn_committed(self, event: HookEvent) -> None:
        details = event.payload if isinstance(event.payload, Mapping) else {}
        metadata = details.get("metadata") if isinstance(details.get("metadata"), Mapping) else {}
        if (
            (not self.memory_write_enabled and not self.memory_archive_enabled)
            or (metadata.get("agent_originated") is True and not self.memory_archive_enabled)
        ):
            return
        await asyncio.to_thread(
            self._record_diagnostic, "info", "memory_processing", "committed_turn"
        )
        try:
            await self._process_committed_turn(event)
        except Exception as exc:
            from cyrene.platform.doctor.evidence import error_code
            await asyncio.to_thread(
                self._record_diagnostic, "failed", error_code(exc), "committed_turn"
            )
            raise

    async def _process_committed_turn(self, event: HookEvent) -> None:
        """Archive and learn only after Workbench durably accepts the turn."""

        details = event.payload if isinstance(event.payload, Mapping) else {}
        if str(details.get("status") or "") != "completed":
            return
        metadata = details.get("metadata")
        metadata = metadata if isinstance(metadata, Mapping) else {}
        assistant_node_id = str(
            details.get("assistant_node_id") or details.get("node_id") or ""
        )
        public_user = str(
            details.get("user_text")
            or metadata.get("public_user_message")
            or details.get("user_request")
            or ""
        ).strip()
        assistant_text = str(details.get("assistant_text") or "").strip()
        run_data = self.run_data
        await asyncio.to_thread(
            self._archive_completed_exchange,
            details,
            public_user,
            assistant_text,
            run_data,
        )

        learning = self._committed_learning_context(
            details,
            public_user,
            assistant_node_id,
        )
        if learning is None:
            await asyncio.to_thread(
                self._record_diagnostic,
                "skipped",
                "memory_no_committed_context",
                "context",
            )
            return
        (
            messages,
            turn_id,
            run_id,
            anchor_value,
            tree_user_text,
            tree_assistant_text,
            resolved_path,
        ) = learning
        structured_superseded, learning_superseded = await asyncio.to_thread(
            self._supersede_committed_learning, turn_id, run_id
        )
        learning_enabled = self.memory_write_enabled
        command = str(
            metadata.get("command") or run_data.get("command") or ""
        ).strip()
        if not learning_enabled or command or not tree_user_text or not messages:
            await asyncio.to_thread(
                self._record_diagnostic,
                "skipped",
                "memory_write_disabled" if not learning_enabled else "memory_ineligible_content",
                "eligibility",
            )
            return
        snapshot = await asyncio.to_thread(
            self._persist_learning_snapshot,
            messages,
            assistant_node_id,
            run_id,
            anchor_value,
            details,
        )
        if learning_superseded:
            snapshot["supersededTurnId"] = turn_id
        from .project_memory import (
            complete_structured_memory_threshold,
            pending_structured_memory_threshold,
        )

        structured_threshold = await asyncio.to_thread(
            pending_structured_memory_threshold,
            self.session_id,
            messages,
            observed_percent=(self._context_threshold or None),
            snapshot=snapshot,
        )
        if structured_threshold is None and (
            structured_superseded or learning_superseded
        ):
            structured_threshold = int(
                snapshot.get("structuredMemoryThresholdPercent") or 0
            ) or None
        if structured_threshold is None:
            await asyncio.to_thread(
                self._record_diagnostic,
                "skipped",
                "memory_threshold_not_reached",
                "threshold",
            )
            return
        snapshot["structuredMemoryThresholdPercent"] = structured_threshold
        evidence = self.verified_evidence(assistant_node_id, path=resolved_path)
        await self._capture_and_learn(
            tree_user_text,
            tree_assistant_text,
            messages,
            snapshot,
            evidence=evidence,
        )
        await asyncio.to_thread(
            complete_structured_memory_threshold,
            self.session_id,
            turn_id=turn_id,
            round_id=run_id,
            threshold=structured_threshold,
        )
        await asyncio.to_thread(
            self._record_diagnostic,
            "passed",
            "memory_capture_completed",
            "capture_and_learn",
        )

    async def _capture_and_learn(
        self,
        user_text: str,
        assistant_text: str,
        messages: list[dict[str, Any]],
        snapshot: dict[str, Any],
        *,
        evidence: str,
    ) -> None:
        project_id = self.project_id
        if not project_id:
            return
        self.configure_stores()
        from .project_memory import context_auto_trigger_threshold, learn_from_snapshot
        from .structured import capture_from_exchange

        await capture_from_exchange(
            project_id,
            user_text,
            assistant_text,
            verified_evidence=evidence,
            model_gateway=self.model_gateway,
            session_id=self.session_id,
            turn_id=str(snapshot.get("turnId") or ""),
            run_id=str(snapshot.get("roundId") or ""),
        )
        if self._context_threshold:
            snapshot["observedContextThresholdPercent"] = self._context_threshold
        threshold = context_auto_trigger_threshold(
            project_id,
            self.session_id,
            messages,
            observed_percent=(self._context_threshold or None),
        )
        if threshold is not None:
            snapshot["contextThresholdPercent"] = threshold
            await learn_from_snapshot(
                project_id,
                snapshot,
                source="conversation_auto",
                reason=f"context_{threshold}_percent",
                model_gateway=self.model_gateway,
            )

    def trigger_project_learning(self, reason: str, *, node_id: str) -> dict[str, Any]:
        language = self.language
        if not self.is_main:
            return {
                "status": "error",
                "type": "permission_denied",
                "message": localized(
                    "Only the main Agent can trigger project-memory learning.",
                    "只有主 Agent 可以触发项目记忆学习。",
                    language=language,
                ),
            }
        project_id = self.project_id
        if not project_id:
            return {
                "status": "error",
                "type": "not_found",
                "message": localized(
                    "Project-memory learning is only available in a Workbench project chat.",
                    "项目记忆学习仅可在 Workbench 项目对话中使用。",
                    language=language,
                ),
            }
        try:
            from cyrene.workbench.chat.chat_repository import ChatRepository

            record = ChatRepository(self.db_path).get(self.session_id)
            if not record or str(record.get("kind") or "chat") != "chat":
                return {
                    "status": "error",
                    "type": "unsupported_chat_kind",
                    "message": localized(
                        "Only a root Workbench conversation can learn project memory.",
                        "只有 Workbench 根对话可以学习项目记忆。",
                        language=language,
                    ),
                }
        except Exception:
            logger.exception("Could not verify project-memory chat kind")
            return {
                "status": "error",
                "type": "context_unavailable",
                "message": localized(
                    "The Workbench conversation could not be verified.",
                    "无法验证当前 Workbench 对话。",
                    language=language,
                ),
            }
        anchor_value = self._node_value(node_id)
        if anchor_value.get("role") != "assistant":
            return {
                "status": "error",
                "type": "no_completed_context",
                "message": localized(
                    "Project-memory learning requires the current assistant tree node.",
                    "项目记忆学习需要当前助手树节点。",
                    language=language,
                ),
            }
        messages = self.messages(node_id, include_anchor=False)
        if not messages:
            return {
                "status": "error",
                "type": "no_completed_context",
                "message": localized(
                    "No current Agent context is available.",
                    "当前没有可用的 Agent 上下文。",
                    language=language,
                ),
            }
        self.configure_stores()
        from .project_memory import (
            persist_tree_context_snapshot,
            schedule_learning,
        )

        raw_identity = anchor_value.get("model_identity")
        model_identity = dict(raw_identity) if isinstance(raw_identity, Mapping) else {}
        snapshot = persist_tree_context_snapshot(
            self.session_id,
            project_id,
            messages,
            tree_id=self.tree_id,
            tree_node_id=node_id,
            completed_turn_count=int(self.data.get("completed_turn_count") or 0),
            round_id=str(anchor_value.get("run_id") or self.data.get("run_id") or self.run_data.get("round_id") or ""),
            model={
                "id": str(anchor_value.get("model") or ""),
                **model_identity,
            },
            language=language,
        )
        return self._call_owner(
            lambda: schedule_learning(
                project_id,
                snapshot,
                source="agent_tool",
                reason=str(reason or "high_value_evidence"),
                model_gateway=self.model_gateway,
            )
        )

    async def on_stop(self, _event: HookEvent) -> None:
        for pending in tuple(self._background):
            try:
                pending.cancel()
            except Exception:
                logger.debug("Failed to cancel memory task", exc_info=True)


def _bind_hook(
    context: PluginSetupContext,
    event: str,
    suffix: str,
    handler: Callable[[HookEvent], Any],
    *,
    root_only: bool = False,
    config: Mapping[str, Any] | None = None,
    failure_policy: str = "open",
    existing: set[str] | None = None,
) -> None:
    hook_id = f"cyrene-memory-{suffix}"
    plugin_id = f"cyrene_memory.{suffix}"
    hook_ids = existing if existing is not None else {hook.id for hook in context.hooks.list()}
    if hook_id in hook_ids:
        context.hooks.bind_plugin(plugin_id, handler, replace=True)
        if config is not None:
            context.hooks.update_config(hook_id, config)
        context.hooks.update_failure_policy(hook_id, failure_policy)
        return
    context.hooks.register(
        event,
        handler,
        plugin_id=plugin_id,
        hook_id=hook_id,
        root_only=root_only,
        config=config,
        failure_policy=failure_policy,
    )


def setup_memory(context: PluginSetupContext) -> None:
    service = MemoryService.from_setup(context)
    from .archive import configure_archive
    from .short_term import init_short_term

    application_memory = context.services.get("memory")
    memory_data_directory = Path(
        str(
            getattr(application_memory, "data_directory", "")
            or context.data.get("memory_data_directory")
            or context.data_directory
        )
    ).expanduser().resolve()
    init_short_term(memory_data_directory, service.db_path)
    configure_archive(service.db_path)
    service.configure_stores()
    context.provide(MEMORY_SERVICE_ID, service, replace=True)
    existing = {hook.id for hook in context.hooks.list()}
    on_turn_start = with_hook_prefilter(service.on_turn_start, lambda _event: False)
    on_session_end = with_hook_prefilter(service.on_session_end, lambda _event: False)
    on_context_used = with_hook_prefilter(
        service.on_context_used,
        lambda event: service.memory_write_enabled and float(getattr(event.payload, "usage_ratio", 0.0) or 0.0) > 0.0,
    )
    _bind_hook(context, SESSION_START, "session_start", service.on_session_start, root_only=True, existing=existing)
    if "cyrene-memory-turn_start" in existing:
        _bind_hook(context, TURN_START, "turn_start", on_turn_start, root_only=True, existing=existing)
    _bind_hook(
        context,
        CONTEXT_USED,
        "context_used",
        on_context_used,
        config={"include_node_tokens": False},
        existing=existing,
    )
    if "cyrene-memory-session_end" in existing:
        _bind_hook(context, SESSION_END, "session_end", on_session_end, root_only=True, existing=existing)
    _bind_hook(
        context,
        CONVERSATION_TURN_COMMITTED,
        "conversation_turn_committed",
        service.on_conversation_turn_committed,
        root_only=True,
        failure_policy="closed",
        existing=existing,
    )
    _bind_hook(context, STOP, "stop", service.on_stop, existing=existing)


__all__ = ["MEMORY_SERVICE_ID", "MemoryService", "setup_memory"]
