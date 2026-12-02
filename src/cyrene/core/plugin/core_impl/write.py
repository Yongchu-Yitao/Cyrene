"""Fixed Write Plugin."""

from __future__ import annotations

import asyncio
from typing import Any

from ..plugin import Plugin, PluginContext
from ..validation import PluginInputValidationError
from .permission_boundaries import path_boundary, resolved_path


async def write(arguments: dict[str, Any], context: PluginContext) -> str:
    path = resolved_path(arguments.get("path"), context)
    content = str(arguments.get("content", ""))
    mode = str(arguments.get("mode") or "overwrite")

    def write_file() -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        if mode == "append":
            with path.open("a", encoding="utf-8") as stream:
                stream.write(content)
            return
        path.write_text(content, encoding="utf-8")

    try:
        await asyncio.to_thread(write_file)
    except (IsADirectoryError, PermissionError) as exc:
        # Windows can report access denied when opening a directory as a file.
        if not path.is_dir():
            raise
        raise PluginInputValidationError(
            f"{path} is a directory. Supply a file path.",
            path="arguments.path", reason=f"{path} 是目录，请指定文件路径",
        ) from exc
    return f"{'Appended to' if mode == 'append' else 'Wrote'} {path}"


def write_permission_boundary(
    arguments: dict[str, Any],
    context: PluginContext,
) -> dict[str, Any] | None:
    return path_boundary(
        arguments.get("path"),
        context,
        kind="write_permission_request",
        operation="写入/删除操作",
    )


WRITE_PLUGIN = Plugin(
    name="Write",
    description=(
        "Write UTF-8 text without a fixed character limit. When splitting a "
        "file, overwrite with the first chunk, then append later chunks in "
        "separate tool-call turns. End chunks at stable boundaries, never use "
        "overwrite to continue a file, and verify the assembled file before "
        "reporting completion."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "content": {
                "type": "string",
                "description": "Complete UTF-8 text or one complete chunk.",
            },
            "mode": {
                "type": "string",
                "enum": ["overwrite", "append"],
                "default": "overwrite",
                "description": (
                    "Use overwrite for a complete small file or the first "
                    "chunk; use append for each later chunk."
                ),
            },
        },
        "required": ["path", "content"],
        "additionalProperties": False,
    },
    handler=write,
    metadata={
        "resource_effects": ({
            "argument_path": ("path",),
            "kind": "file",
            "access": "write",
            "phase": "both",
        },),
    },
    permission_boundary=write_permission_boundary,
    allow_parallel=False,
    timeout_seconds=30.0,
)


__all__ = ["WRITE_PLUGIN", "write", "write_permission_boundary"]
