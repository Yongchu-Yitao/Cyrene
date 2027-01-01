"""HTTP routes for on-demand Skill Learning and SKILL.md management."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from json import JSONDecodeError

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from cyrene.localization import app_language
from cyrene.workbench.http.errors import localized_error_response

from .distiller import SkillDistiller, TrajectoryReader
from .skills import (
    build_skills,
    normalize_skill_origin,
    normalize_skill_scope,
    read_managed_skill_bundle,
    save_managed_skill,
    uninstall_skill,
    update_managed_skill,
)

logger = logging.getLogger(__name__)


class ProjectScopeResolver:
    """Resolve canonical project UUIDs and matching dataKeys for filtering."""

    def __init__(self, resolve: Callable[[str], str | None]) -> None:
        self._resolve = resolve

    def project_id(self, project: str = "") -> str:
        raw = str(project or "").strip()
        if not raw:
            return ""
        if re.fullmatch(r"project_[A-Za-z0-9]+", raw):
            return raw
        return str(self._resolve(raw) or raw)

    def project_ids(self, project: str = "") -> list[str]:
        raw = str(project or "").strip()
        if not raw:
            return []
        resolved = self.project_id(raw)
        return list(dict.fromkeys((resolved, raw)))


def register_skill_learning_routes(
    router: APIRouter,
    *,
    projects: ProjectScopeResolver,
    trajectory_reader: TrajectoryReader,
    distiller: SkillDistiller,
) -> None:
    @router.get("/api/skills-learning/skills")
    async def api_list_skills_learning(
        project: str = "",
        scope: str = "all",
        origin: str = "all",
    ):
        project_id = projects.project_id(project)
        all_visible = build_skills(project_id=project_id)
        scope_filter = str(scope or "all").strip().lower()
        origin_filter = str(origin or "all").strip().lower()

        filtered = []
        for skill in all_visible:
            if scope_filter in {"project", "global"} and skill.get("scope") != scope_filter:
                continue
            if origin_filter in {"learned", "external"} and skill.get("origin") != origin_filter:
                continue
            filtered.append(skill)

        counts = {
            "total": len(all_visible),
            "project": sum(1 for item in all_visible if item.get("scope") == "project"),
            "global": sum(1 for item in all_visible if item.get("scope") == "global"),
            "learned": sum(1 for item in all_visible if item.get("origin") == "learned"),
            "enabled": sum(1 for item in all_visible if item.get("enabled", True)),
        }
        return {
            "ok": True,
            "project_id": project_id,
            "skills": filtered,
            "counts": counts,
        }

    @router.get("/api/skills-learning/skills/{skill_id}")
    async def api_get_skill_bundle(skill_id: str):
        bundle = read_managed_skill_bundle(skill_id)
        if bundle is None:
            return localized_error_response(
                "Skill not found.",
                "未找到技能。",
                404,
                "skill_not_found",
            )
        return {"ok": True, "skill": bundle}

    @router.put("/api/skills-learning/skills/{skill_id}")
    async def api_update_skill(skill_id: str, request: Request):
        try:
            payload = await request.json()
        except JSONDecodeError:
            payload = {}
        body = payload if isinstance(payload, dict) else {}
        project_id = (
            projects.project_id(str(body.get("project") or body.get("project_id") or ""))
            if ("project" in body or "project_id" in body)
            else None
        )
        result = update_managed_skill(
            skill_id,
            skill_md=body.get("skill_md") if "skill_md" in body else None,
            files=body.get("files") if isinstance(body.get("files"), list) else None,
            enabled=body.get("enabled") if "enabled" in body else None,
            scope=str(body.get("scope")) if "scope" in body else None,
            project_id=project_id,
            tags=body.get("tags") if isinstance(body.get("tags"), list) else None,
            language=app_language(),
        )
        if not result.get("ok"):
            status = 404 if result.get("code") == "skill_not_found" else 400
            return JSONResponse(result, status_code=status)
        bundle = read_managed_skill_bundle(skill_id)
        return {
            "ok": True,
            "skill": bundle or result.get("skill"),
            "warnings": result.get("warnings") or [],
        }

    @router.delete("/api/skills-learning/skills/{skill_id}")
    async def api_delete_skill(skill_id: str):
        removed = uninstall_skill(skill_id)
        if not removed:
            return localized_error_response(
                "Skill not found.",
                "未找到技能。",
                404,
                "skill_not_found",
            )
        return {"ok": True, "skill_id": skill_id}

    @router.get("/api/skills-learning/chats")
    async def api_list_project_chats(project: str = "", limit: int = 30):
        chats = await trajectory_reader.list_project_chats(
            projects.project_ids(project),
            limit=limit,
        )
        return {"ok": True, "chats": chats}

    @router.get("/api/skills-learning/chats/{chat_id}/rounds")
    async def api_list_chat_rounds(chat_id: str, include_text_only: bool = False):
        data = await trajectory_reader.list_chat_rounds(
            chat_id,
            include_text_only=include_text_only,
        )
        return {"ok": True, **data}

    @router.post("/api/skills-learning/draft")
    async def api_generate_skill_draft(request: Request):
        try:
            payload = await request.json()
        except JSONDecodeError:
            payload = {}
        body = payload if isinstance(payload, dict) else {}
        project_id = projects.project_id(str(body.get("project") or body.get("project_id") or ""))
        try:
            result = await distiller.generate_draft(
                mode=str(body.get("mode") or "from_chat"),
                project_id=project_id,
                chat_id=str(body.get("chat_id") or ""),
                round_ids=body.get("round_ids") if isinstance(body.get("round_ids"), list) else None,
                instruction=str(body.get("instruction") or ""),
                prompt_text=str(body.get("prompt_text") or ""),
                target_skill_id=str(body.get("target_skill_id") or ""),
                prefer_script=bool(body.get("prefer_script", False)),
                feedback=str(body.get("feedback") or ""),
                previous_draft=body.get("previous_draft") if isinstance(body.get("previous_draft"), dict) else None,
                language=app_language(),
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Skill draft generation failed")
            return localized_error_response(
                "Failed to generate skill draft.",
                "生成技能草案失败。",
                500,
                "skill_draft_failed",
            )
        if not result.get("ok"):
            status = 404 if result.get("code") == "skill_not_found" else 400
            return JSONResponse(result, status_code=status)
        return result

    @router.post("/api/skills-learning/evaluate-reminder")
    async def api_evaluate_skill_reminder(request: Request):
        try:
            payload = await request.json()
        except JSONDecodeError:
            payload = {}
        body = payload if isinstance(payload, dict) else {}
        project_id = projects.project_id(str(body.get("project") or body.get("project_id") or ""))
        result = await distiller.evaluate_reminder(
            chat_id=str(body.get("chat_id") or ""),
            message_id=str(body.get("message_id") or ""),
            project_id=project_id,
            user_messages=body.get("user_messages") if isinstance(body.get("user_messages"), list) else [],
            tool_counts=body.get("tool_counts") if isinstance(body.get("tool_counts"), dict) else {},
            failed_count=int(body.get("failed_count") or 0),
            assistant_preview=str(body.get("assistant_preview") or ""),
            language=app_language(),
        )
        return result

    @router.post("/api/skills-learning/save")
    async def api_save_skill_draft(request: Request):
        try:
            payload = await request.json()
        except JSONDecodeError:
            payload = {}
        body = payload if isinstance(payload, dict) else {}
        project_id = projects.project_id(str(body.get("project") or body.get("project_id") or ""))
        scope = normalize_skill_scope(
            body.get("scope"),
            default="project" if project_id else "global",
        )
        origin = normalize_skill_origin(body.get("origin"), default="learned")
        result = save_managed_skill(
            skill_md=str(body.get("skill_md") or ""),
            skill_id=str(body.get("id") or body.get("skill_id") or ""),
            name=str(body.get("name") or ""),
            description=str(body.get("description") or ""),
            files=body.get("files") if isinstance(body.get("files"), list) else None,
            scope=scope,
            project_id=project_id,
            origin=origin,
            tags=body.get("tags") if isinstance(body.get("tags"), list) else None,
            learned_from=body.get("learned_from") if isinstance(body.get("learned_from"), dict) else None,
            replace_existing=bool(body.get("replace", False)),
            enabled=bool(body.get("enabled", True)),
            language=app_language(),
        )
        if not result.get("ok"):
            return JSONResponse(result, status_code=400)
        saved = result.get("skill") or {}
        bundle = read_managed_skill_bundle(str(saved.get("id") or ""))
        return {
            "ok": True,
            "skill": bundle or saved,
            "warnings": result.get("warnings") or [],
        }


__all__ = ["ProjectScopeResolver", "register_skill_learning_routes"]
