"""Tool implementation for analyze_attachment."""

from __future__ import annotations

from typing import Any

from cyrene.core.plugin import (
    PluginContext,
    PluginExecutionError,
    PluginFailure,
    PluginInputValidationError,
)

from .definitions import get_native_tool_def
from cyrene.plugins.native_runtime import json_result, plugin_localized, resolve_tool_path
from cyrene.platform.attachments import analyze_attachment

TOOL_NAME = 'analyze_attachment'
TOOL_DEF = get_native_tool_def(TOOL_NAME)


async def _tool_analyze_attachment(args: dict[str, Any], context: PluginContext) -> str:
    path = resolve_tool_path(str(args["path"]))
    prompt = str(args.get("prompt", "") or "")
    force_refresh = bool(args.get("force_refresh", False))
    try:
        result = await analyze_attachment(
            str(path),
            prompt=prompt,
            force_refresh=force_refresh,
            context=context,
        )
    except FileNotFoundError:
        return json_result({
            "error": "attachment_unavailable",
            "path": str(path),
            "message": plugin_localized(
                context,
                "The uploaded attachment is no longer available. Ask the user to upload it again.",
                "上传的附件已不可用，请用户重新上传。",
            ),
            "action": "stop_attachment_analysis",
            "search_elsewhere": False,
        })
    except IsADirectoryError as exc:
        raise PluginInputValidationError(
            f"Path is a directory, not a file: {path}",
            path="arguments.path",
            reason=f"{path} 是目录而非文件，请提供具体文件路径",
        ) from exc
    except PermissionError as exc:
        raise PluginExecutionError(PluginFailure(
            error_code="attachment_permission_denied",
            message=plugin_localized(
                context,
                "Permission denied while accessing {path}.",
                "访问 {path} 时权限不足。",
                path=path,
            ),
            retryable=False,
            retry_scope="different_arguments",
            circuit_scope="none",
        )) from exc
    except TimeoutError as exc:
        raise PluginExecutionError(PluginFailure(
            error_code="attachment_analysis_timeout",
            message=plugin_localized(
                context,
                "Analyzing {path} timed out.",
                "分析 {path} 超时。",
                path=path,
            ),
            retryable=True,
            retry_scope="after_delay",
            circuit_scope="none",
        )) from exc
    except (OSError, ValueError) as exc:
        raise PluginExecutionError(PluginFailure(
            error_code="attachment_analysis_failed",
            message=plugin_localized(
                context,
                "Could not analyze {path}: {reason}",
                "无法分析 {path}：{reason}",
                path=path,
                reason=str(exc) or type(exc).__name__,
            ),
            retryable=False,
            retry_scope="different_arguments",
            circuit_scope="none",
        )) from exc
    return json_result(result)


handler = _tool_analyze_attachment

__all__ = ["TOOL_NAME", "TOOL_DEF", "handler", "_tool_analyze_attachment"]
