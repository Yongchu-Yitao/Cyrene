"""Tool implementation for ListSkills."""

from __future__ import annotations

import json
from typing import Any

from cyrene.core.plugin import PluginContext
from cyrene.plugins.native_runtime import run_context_value
from .definitions import get_native_tool_def
from .skills import build_skills

TOOL_NAME = 'ListSkills'
TOOL_DEF = get_native_tool_def(TOOL_NAME)


async def _tool_list_skills(
    _args: dict[str, Any],
    context: PluginContext,
) -> str:
    project_id = str(run_context_value(context, "project_id") or "").strip()
    skills = [
        {
            "id": s.get("id"),
            "name": s.get("name"),
            "desc": s.get("desc", ""),
            "scope": s.get("scope", "global"),
            "origin": s.get("origin", "external"),
            "enabled": s.get("enabled", True),
            "files": len(s.get("files", [])),
        }
        for s in build_skills(project_id=project_id)
    ]
    return json.dumps({"ok": True, "skills": skills}, ensure_ascii=False)


handler = _tool_list_skills

__all__ = ["TOOL_NAME", "TOOL_DEF", "handler", "_tool_list_skills"]
