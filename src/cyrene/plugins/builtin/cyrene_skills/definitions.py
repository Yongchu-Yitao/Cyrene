"""Editable input schemas used by this Plugin pack."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

_TOOL_DEFS: tuple[dict[str, Any], ...] = (
    {
        "type": "function",
        "function": {
            "name": "InstallSkill",
            "description": (
                "Install a skill from a local path. Supports .md / .txt / .prompt / "
                ".json / .yaml / .yml files, directories containing SKILL.md, and .zip "
                "archives. The skill is copied into managed storage, registered, enabled, "
                "and exposed to the agent catalog on the next conversation turn."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": (
                            "Absolute or workspace-relative path to the skill file, "
                            "directory, or zip archive."
                        ),
                    },
                    "scope": {
                        "type": "string",
                        "enum": ["project", "global"],
                        "description": (
                            "Optional visibility scope: 'project' (current project only) "
                            "or 'global' (all projects). Defaults to 'global' for path imports."
                        ),
                    },
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "SaveSkill",
            "description": (
                "Create or update a reusable SKILL.md directly in managed Cyrene storage "
                "without leaving temporary files in the user's workspace. Use this when "
                "the user asks to save a workflow, SOP, or repeated procedure as a reusable "
                "skill. Defaults to current project scope and becomes available via "
                "LoadSkill and /skill:<id> on the next turn."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "id": {
                        "type": "string",
                        "description": (
                            "Optional stable slug ID (e.g. 'release-checklist'). "
                            "Derived from name if omitted."
                        ),
                    },
                    "name": {
                        "type": "string",
                        "description": "Concise human-readable skill title.",
                    },
                    "description": {
                        "type": "string",
                        "description": "One-sentence summary of when and why to use this skill.",
                    },
                    "skill_md": {
                        "type": "string",
                        "description": (
                            "Complete SKILL.md Markdown content (including optional YAML "
                            "frontmatter, trigger criteria, parameters, steps, and notes)."
                        ),
                    },
                    "files": {
                        "type": "array",
                        "description": (
                            "Optional text helper files relative to the skill root "
                            "(e.g. scripts/run.py or references/checklist.md). Only include "
                            "scripts for pure local CLI/data tasks."
                        ),
                        "items": {
                            "type": "object",
                            "properties": {
                                "path": {"type": "string"},
                                "content": {"type": "string"},
                            },
                            "required": ["path", "content"],
                        },
                    },
                    "scope": {
                        "type": "string",
                        "enum": ["project", "global"],
                        "description": (
                            "Visibility scope: 'project' (default, current project only) "
                            "or 'global' (shared across all projects)."
                        ),
                    },
                    "tags": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional short discovery tags.",
                    },
                    "replace": {
                        "type": "boolean",
                        "description": (
                            "Set true to update an existing skill with the same id."
                        ),
                    },
                },
                "required": ["name", "skill_md"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ListSkills",
            "description": (
                "List installed skills visible to the current project with their ID, "
                "name, description, scope, origin, and enabled status."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "LoadSkill",
            "description": (
                "Load the complete SKILL.md and resource inventory for one enabled "
                "Skill. Loaded instructions apply only to the current agent task."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "skill_id": {
                        "type": "string",
                        "description": "Exact Skill ID or name returned by SearchSkills.",
                    },
                },
                "required": ["skill_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ReadSkillResource",
            "description": (
                "Read one text resource declared by a loaded Skill. Paths are confined "
                "to the Skill root; binary resources return metadata only."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "skill_id": {
                        "type": "string",
                        "description": "Exact enabled Skill ID or name.",
                    },
                    "path": {
                        "type": "string",
                        "description": "Relative resource path from the Skill resource inventory.",
                    },
                },
                "required": ["skill_id", "path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "SearchSkills",
            "description": (
                "Search enabled Skills visible to the current project by ID, name, "
                "full description, and tags. Use this when the relevant Skill is not "
                "already obvious from the injected catalog. Returns metadata only; "
                "call LoadSkill before following a Skill."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Words describing the capability or workflow to find.",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "UninstallSkill",
            "description": (
                "Uninstall a skill by its ID or name. Removes the skill files and "
                "unregisters it."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "skill_id": {
                        "type": "string",
                        "description": "The ID or name of the skill to uninstall.",
                    },
                },
                "required": ["skill_id"],
            },
        },
    },
)

_TOOL_DEFS_BY_NAME = {
    str(item["function"]["name"]): item
    for item in _TOOL_DEFS
}


def get_native_tool_def(name: str) -> dict[str, Any]:
    """Return an editable-pack-local copy of one declared schema."""

    target = str(name)
    try:
        definition = _TOOL_DEFS_BY_NAME[target]
    except KeyError as exc:
        raise KeyError(f"unknown local tool definition: {target}") from exc
    return deepcopy(definition)


__all__ = ["get_native_tool_def"]
