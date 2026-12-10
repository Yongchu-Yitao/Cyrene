"""Fixed Read Plugin."""

from __future__ import annotations

import asyncio
import mimetypes
from typing import Any

from ..context import plugin_localized
from ..plugin import Plugin, PluginContext, PluginExecutionError, PluginFailure
from ..validation import PluginInputValidationError
from .permission_boundaries import path_boundary, resolved_path


_resolve_path = resolved_path


def read_permission_boundary(
    arguments: dict[str, Any],
    context: PluginContext,
) -> dict[str, Any] | None:
    return path_boundary(
        arguments.get("path"),
        context,
        kind="read_elevation",
        operation="读取操作",
    )


async def read(arguments: dict[str, Any], context: PluginContext) -> str | dict[str, Any]:
    path = _resolve_path(arguments.get("path"), context)
    start_line = arguments.get("start_line")
    end_line = arguments.get("end_line")
    try:
        content = await asyncio.to_thread(path.read_text, encoding="utf-8")
        if "\x00" in content:
            raise UnicodeError("File contains NUL bytes")
    except FileNotFoundError as exc:
        raise PluginInputValidationError(
            f"File not found: {path}", path="arguments.path", reason=f"找不到文件 {path}",
        ) from exc
    except IsADirectoryError as exc:
        raise PluginInputValidationError(
            f"Path is a directory, not a file: {path}. Use Glob to list files in this directory.",
            path="arguments.path",
            reason=f"{path} 是目录而非文件，请使用 Glob 列出目录中的文件",
        ) from exc
    except PermissionError as exc:
        raise PluginExecutionError(PluginFailure(
            error_code="read_permission_denied",
            message=plugin_localized(
                context,
                "Permission denied while reading {path}.",
                "读取 {path} 时权限不足。",
                path=path,
            ),
            retryable=False,
            retry_scope="different_arguments",
            circuit_scope="none",
        )) from exc
    except UnicodeError as exc:
        if start_line is None and end_line is None:
            from cyrene.platform.attachments import (
                is_image_path,
                prepare_native_image_observation,
                session_primary_supports_vision,
            )

            if is_image_path(path) and session_primary_supports_vision(context):
                try:
                    obs = await asyncio.to_thread(prepare_native_image_observation, path)
                except Exception:
                    obs = None
                if obs is not None:
                    return {
                        "kind": "image",
                        "path": str(path),
                        "image_meta": {
                            "format": obs["format"],
                            "width": obs["original_width"],
                            "height": obs["original_height"],
                        },
                        "note": plugin_localized(
                            context,
                            "Image loaded directly into your visual context.",
                            "图片已直接加载到当前视觉上下文中。",
                        ),
                        "_cyrene_image_observation": obs,
                    }
        media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        message = plugin_localized(
            context,
            "Read only supports UTF-8 text. This file could not be read as UTF-8 text "
            "(inferred type: {media_type}). For images, PDFs, or other attachments, "
            "use analyze_attachment with the same path; use toolbox to discover or "
            "activate it if needed. For text in another encoding, decode it using "
            "the correct encoding. Retrying Read or re-uploading the same file will "
            "not fix this format mismatch.",
            "Read 仅支持 UTF-8 文本，无法将此文件作为 UTF-8 文本读取"
            "（推测类型：{media_type}）。图片、PDF 等附件请使用 analyze_attachment，"
            "传入相同 path；如工具未加载，请通过 toolbox 查找或激活。"
            "其他编码的文本请使用正确编码解码。重试 Read 或重新上传相同文件"
            "无法解决此格式不匹配问题。",
            media_type=media_type,
        )
        raise PluginExecutionError(PluginFailure(
            error_code="read_unsupported_format",
            message=message,
            details={"path": str(path), "inferred_media_type": media_type,
                     "suggested_tool": "analyze_attachment"},
        )) from exc
    if start_line is None and end_line is None:
        return content

    start = int(start_line or 1)
    end = int(end_line) if end_line is not None else None
    if end is not None and end < start:
        raise PluginInputValidationError(
            f"end_line must be greater than or equal to start_line (got {end} and {start})",
            path="arguments.end_line", reason=f"结束行 {end} 不能小于起始行 {start}",
        )
    return "".join(content.splitlines(keepends=True)[start - 1:end])


READ_PLUGIN = Plugin(
    name="Read",
    description=(
        "Read a UTF-8 text file, optionally selecting a 1-based inclusive "
        "line range. When the active model supports vision, Read can also "
        "load image files directly into the model's visual context. For PDFs, "
        "Office documents, binary files, or images on text-only models, use "
        "analyze_attachment (discover it through toolbox if needed)."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "start_line": {
                "type": "integer",
                "minimum": 1,
                "description": "First line to return (1-based, inclusive).",
            },
            "end_line": {
                "type": "integer",
                "minimum": 1,
                "description": "Last line to return (1-based, inclusive).",
            },
        },
        "required": ["path"],
        "additionalProperties": False,
    },
    handler=read,
    metadata={
        "read_only": True,
        "resource_effects": ({
            "argument_path": ("path",),
            "kind": "file",
            "access": "read",
            "phase": "both",
        },),
    },
    permission_boundary=read_permission_boundary,
    allow_parallel=True,
    timeout_seconds=30.0,
)


__all__ = ["READ_PLUGIN", "read", "read_permission_boundary"]
