"""Tool implementation for SaveSkill (direct SKILL.md creation without workspace temp files)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from cyrene.core.plugin import PluginContext
from cyrene.plugins.native_runtime import (
    plugin_language,
    plugin_localized,
    run_context_value,
)
from .definitions import get_native_tool_def
from .skills import save_managed_skill

TOOL_NAME = "SaveSkill"
TOOL_DEF = get_native_tool_def(TOOL_NAME)


async def _tool_save_skill(
    args: dict[str, Any],
    context: PluginContext,
) -> str:
    skill_md = str(args.get("skill_md") or "").strip()
    if not skill_md:
        return json.dumps(
            {
                "ok": False,
                "code": "skill_md_required",
                "error": plugin_localized(
                    context,
                    "skill_md content is required.",
                    "必须提供 skill_md 内容。",
                ),
            },
            ensure_ascii=False,
        )

    skill_id = str(args.get("id") or "").strip()
    name = str(args.get("name") or "").strip()
    description = str(args.get("description") or "").strip()
    scope = str(args.get("scope") or "project").strip().lower() or "project"
    replace = bool(args.get("replace", False))
    raw_files = args.get("files") if isinstance(args.get("files"), list) else []
    raw_tags = args.get("tags") if isinstance(args.get("tags"), list) else []

    project_id = str(run_context_value(context, "project_id") or "").strip()
    session_id = str(run_context_value(context, "session_id") or "").strip()
    round_id = str(run_context_value(context, "round_id") or "").strip()
    session_title = str(run_context_value(context, "session_title") or "").strip()

    learned_from = (
        {
            "chat_id": session_id,
            "chat_title": session_title,
            "round_ids": [round_id] if round_id else [],
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        if session_id
        else None
    )

    result = save_managed_skill(
        skill_md=skill_md,
        skill_id=skill_id,
        name=name,
        description=description,
        files=raw_files,
        scope=scope,
        project_id=project_id,
        origin="learned",
        tags=raw_tags,
        learned_from=learned_from,
        replace_existing=replace,
        enabled=True,
        language=plugin_language(context),
    )
    if not result.get("ok"):
        return json.dumps(
            {
                "ok": False,
                "code": str(result.get("code") or "skill_save_failed"),
                "error": str(
                    result.get("error")
                    or plugin_localized(
                        context,
                        "The skill could not be saved.",
                        "无法保存技能。",
                    )
                ),
            },
            ensure_ascii=False,
        )

    skill = result.get("skill") or {}
    saved_id = str(skill.get("id") or "")
    return json.dumps(
        {
            "ok": True,
            "skill": {
                "id": saved_id,
                "name": skill.get("name"),
                "desc": skill.get("desc"),
                "scope": skill.get("scope"),
                "project_id": skill.get("project_id", ""),
                "origin": skill.get("origin", "learned"),
                "enabled": skill.get("enabled", True),
                "slash_command": f"/skill:{saved_id}" if saved_id else "",
                "files": len(skill.get("files") or []),
            },
            "warnings": result.get("warnings") or [],
        },
        ensure_ascii=False,
    )


handler = _tool_save_skill

__all__ = ["TOOL_NAME", "TOOL_DEF", "handler", "_tool_save_skill"]
