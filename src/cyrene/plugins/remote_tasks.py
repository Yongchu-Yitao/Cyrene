"""Shared work-device contracts and calls through the active Remote service."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

TASK_GRANTS = frozenset({"chat:create", "chat:send", "chat:read", "chat:guide", "chat:interrupt", "artifact:read"})
MAX_REMOTE_TRANSFER_BYTES = 2 * 1024 * 1024 * 1024


def stream_sha256_and_size(path: Path, *, chunk_bytes: int = 512 * 1024) -> tuple[int, str]:
    """Measure and hash a file using bounded reads."""
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_bytes):
            digest.update(chunk)
            size += len(chunk)
    return size, digest.hexdigest()


def _remote_service() -> Any:
    from cyrene.core.plugin import application_plugin_service

    service = application_plugin_service("remote")
    if service is None:
        raise ConnectionError("工作设备不可用：远程服务未开启。")
    return service


async def check_task_device(device: str) -> dict[str, Any]:
    return await _remote_service().check_task_device(device)


async def upload_work_device_file(*args: Any, **kwargs: Any) -> dict[str, Any]:
    return await _remote_service().upload_work_device_file(*args, **kwargs)


async def download_work_device_file(*args: Any, **kwargs: Any) -> dict[str, Any]:
    return await _remote_service().download_work_device_file(*args, **kwargs)
