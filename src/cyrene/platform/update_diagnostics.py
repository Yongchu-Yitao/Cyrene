"""Preserve installer failures after the desktop process has exited."""

import hashlib
import json
import logging
from pathlib import Path

import httpx

from cyrene.localization import localized

logger = logging.getLogger(__name__)


def describe_error(exc: Exception) -> str:
    if isinstance(exc, httpx.TimeoutException):
        return localized(
            "The update service timed out. Please try again later.",
            "连接更新服务超时，请稍后重试。",
        )
    if isinstance(exc, httpx.HTTPStatusError):
        logger.warning("Update server returned HTTP %s", exc.response.status_code)
        return localized(
            "The update service is temporarily unavailable. Please try again later.",
            "更新服务暂时异常，请稍后再试。",
        )
    if isinstance(exc, httpx.RequestError):
        logger.warning("Update server request error (%s): %s", type(exc).__name__, exc)
        return localized(
            "Unable to connect to the update service. Please check your network or proxy settings.",
            "无法连接更新服务，请检查网络或代理设置。",
        )
    if isinstance(exc, PermissionError):
        return localized(
            "Permission denied while accessing the update package.",
            "无法读写更新包：权限不足或文件被占用。",
        )
    if isinstance(exc, OSError):
        logger.warning("Update file operation failed (errno=%s): %s", exc.errno, exc)
        return localized(
            "Unable to save the update file. Please check available disk space and permissions.",
            "保存更新文件失败，请检查磁盘空间或文件权限。",
        )
    if isinstance(exc, ValueError) and str(exc).strip():
        return str(exc).strip()
    logger.warning("Unexpected update error (%s): %s", type(exc).__name__, exc)
    return localized(
        "Update failed. Please try again later.",
        "更新失败，请稍后重试。",
    )


def windows_report_script(report_literal: str) -> str:
    return f"""
$reportPath = {report_literal}
$stage = 'waiting_for_exit'
function Write-UpdateResult {{
    param([string]$Status, [string]$Message, [int]$ExitCode = 0)
    @{{status=$Status; stage=$stage; error=$Message; exit_code=$ExitCode;
       package=$updatePath; log_path=$logPath; time=(Get-Date).ToString('o')}} |
        ConvertTo-Json -Compress | Set-Content -LiteralPath $reportPath -Encoding UTF8
}}
"""


def notify_install_failure(report_path: Path) -> None:
    """Deliver a persisted failure once, without depending on network access."""
    try:
        if not report_path.is_file():
            return
        raw = report_path.read_text(encoding="utf-8-sig")
        report = json.loads(raw)
        if not isinstance(report, dict) or report.get("status") != "failed":
            return
        from cyrene.platform import settings_store
        from cyrene.workbench.application.notifications import append_notification

        fingerprint = hashlib.sha256(raw.encode()).hexdigest()
        if settings_store.get("update_install_failure_notified", "") == fingerprint:
            return
        logger.warning(
            "Previous update failed: stage=%s error=%s exit_code=%s log=%s",
            report.get("stage", ""),
            report.get("error", ""),
            report.get("exit_code", ""),
            report.get("log_path", ""),
        )
        append_notification(
            title=localized("The previous update failed", "上次更新未完成"),
            body=localized(
                "The previous update could not be completed. Please try updating again, or export logs in Settings → About if the problem persists.",
                "上次更新未能完成，请重新尝试更新；如反复失败，可在“设置 → 关于”中导出日志反馈。",
            ),
            tab="system", source="updater", source_label=localized("Update", "应用更新"),
            meta={
                "category": "app_update",
                "stage": "install_failed",
                "failedStage": report.get("stage", ""),
                "error": report.get("error", ""),
                "exitCode": report.get("exit_code", ""),
                "logPath": report.get("log_path", ""),
                "reportPath": str(report_path),
            },
        )
        settings_store.set_("update_install_failure_notified", fingerprint)
    except Exception:
        logger.warning("Unable to report previous installer failure", exc_info=True)
