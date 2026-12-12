"""Standalone Edit Plugin."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import tempfile
import threading
from typing import Any
import weakref

from cyrene.core.plugin import (
    Plugin,
    PluginContext,
    PluginExecutionError,
    PluginFailure,
    PluginInputValidationError,
)
from cyrene.core.plugin.core_impl.permission_boundaries import path_boundary
from cyrene.plugins.native_runtime import plugin_localized

_PATH_LOCKS_GUARD = threading.Lock()
_PATH_LOCKS: weakref.WeakValueDictionary[str, threading.Lock] = weakref.WeakValueDictionary()


def _path_lock(path: Path) -> threading.Lock:
    key = str(path)
    with _PATH_LOCKS_GUARD:
        lock = _PATH_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _PATH_LOCKS[key] = lock
        return lock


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


def _normalize_edit_specs(
    arguments: dict[str, Any],
) -> tuple[list[tuple[str, str, bool]], bool]:
    """Return ([(old_string, new_string, replace_all), ...], is_batch)."""
    has_batch = "edits" in arguments and arguments["edits"] is not None
    has_single = "old_string" in arguments or "new_string" in arguments
    if has_batch and has_single:
        raise PluginInputValidationError(
            "Provide either old_string/new_string or edits, not both.",
            path="arguments.edits",
            reason="不能同时传入 edits 和 old_string/new_string，请二选一",
        )
    if has_batch:
        raw_edits = arguments["edits"]
        if not isinstance(raw_edits, list) or not raw_edits:
            raise PluginInputValidationError(
                "edits must be a non-empty list of {old_string, new_string} objects.",
                path="arguments.edits",
                reason="edits 必须为非空数组，每项包含 old_string 和 new_string",
            )
        specs: list[tuple[str, str, bool]] = []
        for idx, item in enumerate(raw_edits):
            if not isinstance(item, dict):
                raise PluginInputValidationError(
                    f"edits[{idx}] must be an object with old_string and new_string.",
                    path=f"arguments.edits[{idx}]",
                    reason=f"edits[{idx}] 必须是包含 old_string 和 new_string 的对象",
                )
            old_val = item.get("old_string")
            new_val = item.get("new_string")
            if not isinstance(old_val, str) or not old_val:
                raise PluginInputValidationError(
                    f"edits[{idx}].old_string must be a non-empty string.",
                    path=f"arguments.edits[{idx}].old_string",
                    reason=f"edits[{idx}].old_string 必须为非空字符串",
                )
            if not isinstance(new_val, str):
                raise PluginInputValidationError(
                    f"edits[{idx}].new_string must be a string.",
                    path=f"arguments.edits[{idx}].new_string",
                    reason=f"edits[{idx}].new_string 必须为字符串",
                )
            specs.append((old_val, new_val, bool(item.get("replace_all", False))))
        return specs, True

    if "old_string" not in arguments or "new_string" not in arguments:
        raise PluginInputValidationError(
            "Provide old_string and new_string (or an edits array).",
            path="arguments",
            reason="请提供 old_string 和 new_string，或使用 edits 数组进行多处编辑",
        )
    old_val = arguments["old_string"]
    new_val = arguments["new_string"]
    if not isinstance(old_val, str) or not old_val:
        raise PluginInputValidationError(
            "old_string must be a non-empty string.",
            path="arguments.old_string",
            reason="old_string 必须为非空字符串",
        )
    if not isinstance(new_val, str):
        raise PluginInputValidationError(
            "new_string must be a string.",
            path="arguments.new_string",
            reason="new_string 必须为字符串",
        )
    return [(old_val, new_val, bool(arguments.get("replace_all", False)))], False


def _find_occurrences(content: str, needle: str) -> list[tuple[int, int]]:
    matches: list[tuple[int, int]] = []
    step = len(needle)
    start = 0
    while True:
        idx = content.find(needle, start)
        if idx < 0:
            break
        matches.append((idx, idx + step))
        start = idx + step
    return matches


def _atomic_write_text(path: Path, text: str) -> None:
    mode: int | None = None
    try:
        mode = path.stat().st_mode
    except OSError:
        mode = None
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=str(path.parent),
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
        if mode is not None:
            try:
                os.chmod(tmp_path, mode)
            except OSError:
                pass
        os.replace(tmp_path, path)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _edit_file_batch(
    path: Path,
    specs: list[tuple[str, str, bool]],
    *,
    is_batch: bool,
) -> int:
    with _path_lock(path):
        content = path.read_text(encoding="utf-8")
        if not is_batch:
            old_string, new_string, replace_all = specs[0]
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
            _atomic_write_text(path, updated)
            return occurrences if replace_all else 1

        errors: list[str] = []
        errors_zh: list[str] = []
        spans: list[tuple[int, int, str, int]] = []
        for idx, (old_string, new_string, replace_all) in enumerate(specs):
            matches = _find_occurrences(content, old_string)
            if not matches:
                errors.append(f"edits[{idx}]: old_string not found in {path}")
                errors_zh.append(f"edits[{idx}]：在 {path} 中未找到待替换文本")
                continue
            if len(matches) > 1 and not replace_all:
                errors.append(
                    f"edits[{idx}]: old_string matched {len(matches)} times; "
                    "supply a unique match or set replace_all=true"
                )
                errors_zh.append(
                    f"edits[{idx}]：匹配到 {len(matches)} 处；请提供唯一匹配或设置 replace_all=true"
                )
                continue
            selected = matches if replace_all else matches[:1]
            for start, end in selected:
                spans.append((start, end, new_string, idx))

        spans.sort(key=lambda item: (item[0], item[1], item[3]))
        for prev, curr in zip(spans, spans[1:]):
            if prev[1] > curr[0]:
                errors.append(
                    f"edits[{prev[3]}] and edits[{curr[3]}] overlap in {path}; "
                    "combine adjacent changes into one edit"
                )
                errors_zh.append(
                    f"edits[{prev[3]}] 与 edits[{curr[3]}] 匹配区间重叠，请合并为同一条编辑"
                )

        if errors:
            raise PluginInputValidationError(
                f"No edits were applied to {path}: " + "; ".join(errors),
                path="arguments.edits",
                reason=f"未对 {path} 应用任何修改：" + "；".join(errors_zh),
            )

        pieces: list[str] = []
        cursor = 0
        for start, end, replacement, _idx in spans:
            pieces.append(content[cursor:start])
            pieces.append(replacement)
            cursor = end
        pieces.append(content[cursor:])
        _atomic_write_text(path, "".join(pieces))
        return len(spans)


async def edit(arguments: dict[str, Any], context: PluginContext) -> str:
    try:
        path = _resolve_path(arguments["path"], context)
    except ValueError as exc:
        detail = str(exc) or "Invalid path."
        raise PluginInputValidationError(detail, path="arguments.path", reason=detail) from exc
    specs, is_batch = _normalize_edit_specs(arguments)
    try:
        replacements = await asyncio.to_thread(
            _edit_file_batch,
            path,
            specs,
            is_batch=is_batch,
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
    description=(
        "Replace one exact string (old_string/new_string) or multiple non-overlapping "
        "exact strings atomically (edits array) in a UTF-8 text file."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "path": {"type": "string", "minLength": 1},
            "old_string": {
                "type": "string",
                "minLength": 1,
                "description": "Exact text to replace for a single edit (omit when using edits).",
            },
            "new_string": {
                "type": "string",
                "description": "Replacement text for old_string (omit when using edits).",
            },
            "replace_all": {
                "type": "boolean",
                "description": "Replace every occurrence instead of requiring exactly one.",
            },
            "edits": {
                "type": "array",
                "minItems": 1,
                "description": (
                    "Multiple non-overlapping exact replacements applied atomically in one call. "
                    "Each edit is matched against the original file before any write; if any edit "
                    "fails or overlaps, no edits are applied."
                ),
                "items": {
                    "type": "object",
                    "properties": {
                        "old_string": {"type": "string", "minLength": 1},
                        "new_string": {"type": "string"},
                        "replace_all": {
                            "type": "boolean",
                            "description": "Replace every occurrence of this edit's old_string instead of requiring exactly one.",
                        },
                    },
                    "required": ["old_string", "new_string"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["path"],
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
    allow_parallel=True,
    timeout_seconds=30.0,
)


__all__ = ["plugin"]
