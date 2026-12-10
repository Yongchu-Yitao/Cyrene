"""Standalone Edit Plugin."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from cyrene.core.plugin import (
    Plugin,
    PluginContext,
    PluginExecutionError,
    PluginFailure,
    PluginInputValidationError,
)
from cyrene.core.plugin.core_impl.permission_boundaries import path_boundary
from cyrene.plugins.native_runtime import plugin_localized


def _resolve_path(raw_path: Any, context: PluginContext) -> Path:
    value = str(raw_path or "").strip()
    if not value:
        raise ValueError("path cannot be empty")
    path = Path(value).expanduser()
    if path.is_absolute():
        return path.resolve()
    if context.workspace is None:
        raise ValueError("a workspace is required for relative paths")
    return (Path(context.workspace).expanduser() / path).resolve()


def _edit_file(
    path: Path,
    old_string: str,
    new_string: str,
    replace_all: bool,
) -> int:
    content = path.read_text(encoding="utf-8")
    occurrences = content.count(old_string)
    if occurrences == 0:
        raise PluginInputValidationError(
            f"old_string not found in {path}", path="arguments.old_string",
            reason=f"在 {path} 中未找到待替换的文本",
        )
    if occurrences > 1 and not replace_all:
        raise PluginInputValidationError(
            f"old_string matched {occurrences} times in {path}. Supply a unique match "
            "or set replace_all=true to replace every match.",
            path="arguments.old_string",
            reason=f"在 {path} 中匹配到 {occurrences} 处；请提供唯一匹配文本，或用 replace_all=true 替换全部",
        )
    updated = (
        content.replace(old_string, new_string)
        if replace_all
        else content.replace(old_string, new_string, 1)
    )
    path.write_text(updated, encoding="utf-8")
    return occurrences if replace_all else 1


async def edit(arguments: dict[str, Any], context: PluginContext) -> str:
    try:
        path = _resolve_path(arguments["path"], context)
    except ValueError as exc:
        detail = str(exc) or "Invalid path."
        raise PluginInputValidationError(detail, path="arguments.path", reason=detail) from exc
    try:
        replacements = await asyncio.to_thread(
            _edit_file,
            path,
            str(arguments["old_string"]),
            str(arguments["new_string"]),
            bool(arguments.get("replace_all", False)),
        )
    except FileNotFoundError as exc:
        raise PluginInputValidationError(
            f"File not found: {path}. Check the path or use Write to create a new file.",
            path="arguments.path",
            reason=f"找不到文件 {path}；请核对路径或使用 Write 新建文件",
        ) from exc
    except IsADirectoryError as exc:
        raise PluginInputValidationError(
            f"Path is a directory, not a file: {path}",
            path="arguments.path",
            reason=f"{path} 是目录而非文件，请提供具体文件路径",
        ) from exc
    except UnicodeDecodeError as exc:
        raise PluginExecutionError(PluginFailure(
            error_code="edit_unsupported_format",
            message=plugin_localized(
                context,
                "Edit only supports UTF-8 text files; {path} could not be decoded as UTF-8.",
                "Edit 仅支持 UTF-8 文本文件，无法按 UTF-8 解码 {path}。",
                path=path,
            ),
            retryable=False,
            retry_scope="different_arguments",
            circuit_scope="none",
        )) from exc
    except PermissionError as exc:
        raise PluginExecutionError(PluginFailure(
            error_code="edit_permission_denied",
            message=plugin_localized(
                context,
                "Permission denied while editing {path}.",
                "编辑 {path} 时权限不足。",
                path=path,
            ),
            retryable=False,
            retry_scope="different_arguments",
            circuit_scope="none",
        )) from exc
    return plugin_localized(
        context,
        "Edited {path}. Replacements: {count}",
        "已编辑 {path}。替换次数：{count}",
        path=path,
        count=replacements,
    )


def edit_permission_boundary(
    arguments: dict[str, Any],
    context: PluginContext,
) -> dict[str, Any] | None:
    return path_boundary(
        arguments.get("path"),
        context,
        kind="write_permission_request",
        operation="写入/删除操作",
    )
plugin = Plugin(
    name="Edit",
    description="Replace an exact string in a text file.",
    input_schema={
        "type": "object",
        "properties": {
            "path": {"type": "string", "minLength": 1},
            "old_string": {"type": "string", "minLength": 1},
            "new_string": {"type": "string"},
            "replace_all": {
                "type": "boolean",
                "description": "Replace every occurrence instead of requiring exactly one.",
            },
        },
        "required": ["path", "old_string", "new_string"],
        "additionalProperties": False,
    },
    handler=edit,
    metadata={
        "agent_exposure": "direct",
        "argument_aliases": {
            "old_text": "old_string",
            "new_text": "new_string",
        },
        "resource_effects": ({
            "argument_path": ("path",),
            "kind": "file",
            "access": "write",
            "phase": "both",
        },),
    },
    permission_boundary=edit_permission_boundary,
    allow_parallel=False,
    timeout_seconds=30.0,
)


__all__ = ["plugin"]
