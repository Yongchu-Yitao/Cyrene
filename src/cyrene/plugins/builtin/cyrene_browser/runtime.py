"""Plugin-owned browser automation shared by Electron and optional Playwright runtimes.

Electron desktop uses its embedded Chromium through a local authenticated RPC
bridge, so the visible native tab and agent actions share one persistent profile.
Non-Electron runs use ``httpx`` for basic fetching and can opt into Playwright for
a persistent browser context, WebSocket screencast, and headed login takeover.

Tools exposed to the agent (see ``tools.py``):
  - ``browser_navigate`` — open a page in the shared session, return readable text
  - ``browser_snapshot`` — inspect visible elements with refs and boxes
  - ``browser_screenshot`` — screenshot the current page or a provided URL
  - ``browser_click`` / ``browser_click_ref`` / ``browser_click_at``
  - ``browser_type`` / ``browser_type_ref``
  - ``browser_key_press`` / ``browser_key_down`` / ``browser_key_up`` / ``browser_key_type``
  - ``browser_wait`` / ``browser_network_log``

The ``_BrowserSession`` implementation is only used outside Electron. If optional
Playwright cannot be loaded, browser automation degrades to text-only HTTP fetching
where possible.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import importlib
import ipaddress
import json
import logging
import os
import platform
import re
import secrets
import shutil
import socket
import tempfile
import threading
import time
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

from cyrene.localization import accept_language, locale_tag, localized
from cyrene.platform.paths import TEMP_DIR

logger = logging.getLogger(__name__)


def _l(en: str, zh: str, **values: Any) -> str:
    return localized(en, zh, **values)


_BROWSER_ERROR_MESSAGES: dict[str, tuple[str, str]] = {
    "ALREADY_AT_TARGET": (
        "The active browser tab is already at the requested URL; browser_navigate was not executed.",
        "当前浏览器标签页已位于请求的网址，因此未执行 browser_navigate。",
    ),
    "AMBIGUOUS_TEXT_TARGET": (
        "More than one browser element matches that text. Use a fresh browser_snapshot and a specific ref.",
        "有多个浏览器元素匹配该文本。请重新获取 browser_snapshot 并使用明确的 ref。",
    ),
    "BROWSER_CLICK_FAILED": (
        "The browser element could not be clicked.",
        "无法点击浏览器元素。",
    ),
    "BROWSER_FETCH_FAILED": (
        "The browser could not fetch the page.",
        "浏览器无法获取该页面。",
    ),
    "BROWSER_HTTP_ERROR": (
        "The browser HTTP request failed.",
        "浏览器 HTTP 请求失败。",
    ),
    "BROWSER_INSPECT_FAILED": (
        "Unable to inspect the page.",
        "无法检查页面。",
    ),
    "BROWSER_KEY_FAILED": (
        "The browser could not send the keyboard input.",
        "浏览器无法发送键盘输入。",
    ),
    "BROWSER_NETWORK_LOG_FAILED": (
        "The browser network log could not be read.",
        "无法读取浏览器网络日志。",
    ),
    "BROWSER_REQUEST_TIMEOUT": (
        "The browser request timed out.",
        "浏览器请求超时。",
    ),
    "BROWSER_RUNTIME_UNAVAILABLE": (
        "Cyrene browser runtime is unavailable.",
        "Cyrene 浏览器运行时不可用。",
    ),
    "BROWSER_SCREENSHOT_FAILED": (
        "The browser screenshot failed.",
        "浏览器截图失败。",
    ),
    "BROWSER_SCROLL_FAILED": (
        "The browser page could not be scrolled.",
        "无法滚动浏览器页面。",
    ),
    "BROWSER_TYPE_FAILED": (
        "The browser could not enter text in that element.",
        "浏览器无法在该元素中输入文本。",
    ),
    "BROWSER_USER_CONTROLLED": (
        "The user is controlling the browser, so Agent browser actions are paused. Wait for the user to return control instead of retrying.",
        "用户正在手动操作浏览器（已接管控制权），Agent 的浏览器操作已暂停。请等待用户交还控制权后再继续，不要反复重试。",
    ),
    "BROWSER_WAIT_FAILED": (
        "The browser could not wait for the page condition.",
        "浏览器无法等待页面条件。",
    ),
    "CHOOSER_ID_UNSUPPORTED": (
        "chooser_id is supported only by the Electron desktop browser.",
        "chooser_id 仅受 Electron 桌面浏览器支持。",
    ),
    "CLICK_DEBOUNCED": (
        "The click was skipped because another Agent click occurred too recently.",
        "由于 Agent 刚刚执行过另一次点击，本次点击已跳过。",
    ),
    "EMPTY_TEXT_TARGET": (
        "A non-empty browser text target is required.",
        "浏览器文本目标不能为空。",
    ),
    "ELEMENT_REF_REQUIRED": (
        "ref is required outside Electron.",
        "在 Electron 之外使用时必须提供 ref。",
    ),
    "FILE_CHOOSER_EXPIRED": (
        "The intercepted file chooser expired or is no longer available.",
        "截获的文件选择器已过期或不再可用。",
    ),
    "FILE_CHOOSER_GUARD_UNAVAILABLE": (
        "Secure file chooser interception is unavailable.",
        "安全文件选择器拦截功能不可用。",
    ),
    "FILE_CHOOSER_INTERCEPTED": (
        "A file chooser was intercepted. Use browser_upload_files with the returned chooser_id.",
        "已截获文件选择器。请使用返回的 chooser_id 调用 browser_upload_files。",
    ),
    "FILE_CHOOSER_TARGET_UNVERIFIED": (
        "The intercepted file input could not be verified.",
        "无法验证截获的文件输入框。",
    ),
    "FILE_INPUT_EXPIRED": (
        "The approved browser upload target expired.",
        "已批准的浏览器上传目标已过期。",
    ),
    "FILE_INPUT_NOT_FOUND": (
        "The browser file input was not found.",
        "未找到浏览器文件输入框。",
    ),
    "INVALID_ELEMENT_REF": (
        "The browser element ref is invalid.",
        "浏览器元素 ref 无效。",
    ),
    "INVALID_KEY": (
        "The requested keyboard key is invalid or unsupported.",
        "请求的键盘按键无效或不受支持。",
    ),
    "INVALID_TARGET_URL": (
        "The target URL is invalid.",
        "目标网址无效。",
    ),
    "MULTIPLE_TABS_UNAVAILABLE": (
        "Multiple browser tabs are only available in the Electron desktop browser.",
        "仅 Electron 桌面浏览器支持多个浏览器标签页。",
    ),
    "NAVIGATION_GUARD_UNAVAILABLE": (
        "The browser navigation guard is unavailable.",
        "浏览器导航保护功能不可用。",
    ),
    "NAVIGATION_URL_BLOCKED": (
        "The requested URL is blocked by the browser security policy.",
        "请求的网址已被浏览器安全策略阻止。",
    ),
    "NO_BROWSER_PAGE": (
        "No page is open. Call browser_navigate first.",
        "当前没有打开的页面。请先调用 browser_navigate。",
    ),
    "PAGE_WAIT_TIMEOUT": (
        "Timed out waiting for the page condition.",
        "等待页面条件时超时。",
    ),
    "PREPARE_UPLOAD_FAILED": (
        "The browser upload target could not be prepared.",
        "无法准备浏览器上传目标。",
    ),
    "READ_ONLY_NAVIGATION_BLOCKED": (
        "Read-only browser screenshots cannot navigate.",
        "只读浏览器截图不能执行导航。",
    ),
    "SET_INPUT_FILES_FAILED": (
        "The browser could not attach the approved files.",
        "浏览器无法附加已批准的文件。",
    ),
    "SNAPSHOT_CREDENTIAL_INVALID": (
        "ui_unreachable requires the unexpired token from the latest browser_snapshot of the active page.",
        "使用 ui_unreachable 时，需要当前页面最新 browser_snapshot 中尚未过期的令牌。",
    ),
    "SNAPSHOT_CREDENTIAL_REQUIRED": (
        "ui_unreachable requires a fresh browser_snapshot credential.",
        "使用 ui_unreachable 时，需要新的 browser_snapshot 凭据。",
    ),
    "SNAPSHOT_CREDENTIAL_UNAVAILABLE": (
        "ui_unreachable requires an interactive browser snapshot.",
        "使用 ui_unreachable 时，需要可交互的浏览器快照。",
    ),
    "TARGET_CHANGED": (
        "The browser target changed before the click, so no click was sent.",
        "浏览器目标在点击前发生变化，因此未发送点击。",
    ),
    "TARGET_CHECK_FAILED": (
        "The browser target could not be verified.",
        "无法验证浏览器目标。",
    ),
    "TARGET_DISABLED": (
        "The browser target is disabled.",
        "浏览器目标已禁用。",
    ),
    "TARGET_NOT_FOUND": (
        "The browser element was not found.",
        "未找到浏览器元素。",
    ),
    "TARGET_NOT_VISIBLE": (
        "The browser element is not visible.",
        "浏览器元素不可见。",
    ),
    "TARGET_NOT_FILE_INPUT": (
        "That browser ref is not a file input.",
        "该浏览器 ref 不是文件输入框。",
    ),
    "TARGET_OBSCURED": (
        "The browser target is covered, so no click was sent.",
        "浏览器目标被遮挡，因此未发送点击。",
    ),
    "TARGET_UNAVAILABLE": (
        "The browser target is unavailable.",
        "浏览器目标不可用。",
    ),
    "TARGET_UNSTABLE": (
        "The browser target kept moving, so no click was sent.",
        "浏览器目标持续移动，因此未发送点击。",
    ),
    "UPLOAD_FILE_CHANGED": (
        "A selected file changed after approval, so the upload was cancelled.",
        "所选文件在批准后发生变化，因此上传已取消。",
    ),
    "UPLOAD_ORIGIN_CHANGED": (
        "The receiving frame changed after approval, so the upload was cancelled.",
        "接收文件的页面框架在批准后发生变化，因此上传已取消。",
    ),
    "UPLOAD_PAGE_CHANGED": (
        "The page changed after approval, so the upload was cancelled.",
        "页面在批准后发生变化，因此上传已取消。",
    ),
    "UPLOAD_SNAPSHOT_FAILED": (
        "The approved file snapshot could not be prepared.",
        "无法准备已批准文件的快照。",
    ),
    "UPLOAD_SNAPSHOT_NOT_CREATED": (
        "The approved file snapshot was not created.",
        "未创建已批准文件的快照。",
    ),
    "UPLOAD_TARGET_CHANGED": (
        "The approved file input changed, so the upload was cancelled.",
        "已批准的文件输入框发生变化，因此上传已取消。",
    ),
    "VISIBLE_LINK_AVAILABLE": (
        "The target URL is available through the visible page UI. Use browser_click_ref from a fresh browser_snapshot.",
        "可通过页面上的可见界面访问目标网址。请从新的 browser_snapshot 中使用 browser_click_ref。",
    ),
    "VISIBLE_LINK_SCAN_FAILED": (
        "The visible-link scan failed.",
        "可见链接扫描失败。",
    ),
}


def _browser_error_for_code(code: Any, fallback_en: str, fallback_zh: str) -> str:
    messages = _BROWSER_ERROR_MESSAGES.get(str(code or "").strip())
    if messages is not None:
        return _l(*messages)
    return _l(fallback_en, fallback_zh)


def _sanitize_browser_result(
    result: dict[str, Any],
    fallback_en: str,
    fallback_zh: str,
) -> dict[str, Any]:
    """Keep stable result fields while replacing native/runtime error details."""

    normalized = _normalize_browser_result(dict(result))
    if normalized.get("ok") is False:
        normalized["error"] = _browser_error_for_code(
            normalized.get("code"),
            fallback_en,
            fallback_zh,
        )
    return normalized


def _browser_failure(
    code: str,
    en: str,
    zh: str,
    **fields: Any,
) -> dict[str, Any]:
    return {
        "ok": False,
        "error": _browser_error_for_code(code, en, zh),
        "code": code,
        **fields,
    }


def _active_plugin_run_identity() -> tuple[str, str]:
    """Return the active Plugin session/round without legacy Agent globals."""

    try:
        from cyrene.core.plugin.execution import current_plugin_execution
        from cyrene.plugins.native_runtime import run_context_value

        execution = current_plugin_execution()
        if execution is None:
            return "", ""
        context = execution.context
        session_id = str(
            run_context_value(context, "session_id")
            or context.tree_id
            or ""
        ).strip()
        round_id = str(
            run_context_value(context, "round_id")
            or run_context_value(context, "run_id")
            or ""
        ).strip()
        return session_id, round_id
    except Exception:
        return "", ""

# ---------------------------------------------------------------------------
# SSRF protection
# ---------------------------------------------------------------------------

_BLOCKED_NETWORKS: tuple[ipaddress._BaseNetwork, ...] = (
    ipaddress.ip_network("127.0.0.0/8"),    # loopback
    ipaddress.ip_network("::1/128"),         # IPv6 loopback
    ipaddress.ip_network("10.0.0.0/8"),      # private class A
    ipaddress.ip_network("172.16.0.0/12"),   # private class B
    ipaddress.ip_network("192.168.0.0/16"),  # private class C
    ipaddress.ip_network("169.254.0.0/16"),  # link-local / cloud metadata (169.254.169.254)
    ipaddress.ip_network("fe80::/10"),       # IPv6 link-local
    ipaddress.ip_network("fc00::/7"),        # IPv6 unique local
    ipaddress.ip_network("0.0.0.0/8"),       # "this" network
    ipaddress.ip_network("100.64.0.0/10"),   # shared address space (RFC 6598)
    ipaddress.ip_network("240.0.0.0/4"),     # reserved
)


class SSRFBlockedError(ValueError):
    """Raised when a URL is rejected by the SSRF protection policy."""


def _normalize_http_url(url: str) -> str:
    """Normalize user-entered browser URLs before validation/navigation."""
    value = str(url or "").strip()
    if not value:
        return value
    parsed = urlparse(value)
    if parsed.scheme:
        return value
    if value.startswith("//"):
        return "https:" + value
    return "https://" + value


_TEMPORARILY_UNAVAILABLE_MARKERS = (
    "暂时无法浏览", "暂时无法访问", "内容暂不可用",
    "temporarily unavailable", "content is not available",
)
_ALTERNATE_ACCESS_MARKERS = (
    "请打开app", "扫码查看", "登录后查看",
    "open in the app", "scan", "sign in", "log in to",
)


def _browser_page_signal(url: str, title: str = "", text: str = "") -> dict[str, Any]:
    """Classify a conservative, site-independent temporary access gate."""
    haystack = re.sub(r"\s+", "", f"{title}\n{text}").lower()
    unavailable = tuple(re.sub(r"\s+", "", marker).lower() for marker in _TEMPORARILY_UNAVAILABLE_MARKERS)
    alternate = tuple(re.sub(r"\s+", "", marker).lower() for marker in _ALTERNATE_ACCESS_MARKERS)
    if any(marker in haystack for marker in unavailable) and any(marker in haystack for marker in alternate):
        return {
            "kind": "access_gate",
            "requires_user_takeover": False,
            "retry_allowed": True,
            "max_retries": 1,
            "cooldown_ms": 10_000,
            "message": localized(
                "Page content is temporarily unavailable. One cooldown retry is allowed; request user takeover if it still fails.",
                "页面内容暂不可用；允许一次有冷却时间的恢复尝试，仍失败时请求用户接管。",
            ),
        }
    return {
        "kind": "normal",
        "requires_user_takeover": False,
        "retry_allowed": True,
        "message": "",
    }


def _page_text_preview(text: str, max_chars: int = 2000) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()[:max_chars]


def _normalize_browser_result(result: dict[str, Any]) -> dict[str, Any]:
    """Normalize Electron's camelCase observation fields for Python tools."""
    if isinstance(result, dict) and "page_signal" not in result and "pageSignal" in result:
        result["page_signal"] = result.pop("pageSignal")
    if isinstance(result, dict) and "snapshot_token" not in result and "snapshotToken" in result:
        result["snapshot_token"] = result.pop("snapshotToken")
    for camel, snake in (
        ("openedNewTab", "opened_new_tab"),
        ("activeTabId", "active_tab_id"),
        ("sourceTabId", "source_tab_id"),
        ("sourceUrl", "source_url"),
    ):
        if isinstance(result, dict) and snake not in result and camel in result:
            result[snake] = result.pop(camel)
    return result


def _check_url(url: str) -> None:
    """Validate *url* before any fetch or navigation.

    Raises SSRFBlockedError for non-http(s) schemes and destinations that
    resolve to loopback, private, link-local, or otherwise reserved IP ranges
    (including the cloud-metadata endpoint 169.254.169.254).
    """
    try:
        parsed = urlparse(url)
    except Exception as exc:
        logger.debug("Malformed browser URL", exc_info=True)
        raise SSRFBlockedError(_l("The URL is invalid.", "网址无效。")) from exc

    if parsed.scheme not in ("http", "https"):
        raise SSRFBlockedError(
            _l(
                "The URL scheme {scheme!r} is blocked; only http and https are allowed.",
                "网址协议 {scheme!r} 已被阻止；仅允许 http 和 https。",
                scheme=parsed.scheme,
            )
        )

    hostname = parsed.hostname
    if not hostname:
        raise SSRFBlockedError(_l("The URL has no hostname.", "网址缺少主机名。"))

    try:
        addr_infos = socket.getaddrinfo(hostname, None)
    except socket.gaierror as exc:
        logger.debug("Could not resolve browser hostname %r", hostname, exc_info=True)
        raise SSRFBlockedError(
            _l(
                "The hostname {hostname!r} could not be resolved.",
                "无法解析主机名 {hostname!r}。",
                hostname=hostname,
            )
        ) from exc

    for (_family, _type, _proto, _canonname, sockaddr) in addr_infos:
        ip_str = sockaddr[0]
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            continue
        for net in _BLOCKED_NETWORKS:
            if ip in net:
                raise SSRFBlockedError(
                    _l(
                        "Navigation to {hostname!r} ({ip}) is blocked because it resolves to a reserved network.",
                        "已阻止导航到 {hostname!r}（{ip}），因为该地址属于保留网络。",
                        hostname=hostname,
                        ip=ip,
                    )
                )


async def _ssrf_redirect_hook(response: httpx.Response) -> None:
    """httpx response event hook — rejects redirects to blocked destinations."""
    if 300 <= response.status_code < 400:
        location = response.headers.get("location", "")
        if location:
            # DNS resolution in _check_url is synchronous on every supported
            # platform. Keep redirects from briefly blocking the shared agent
            # event loop.
            await asyncio.to_thread(
                _check_url,
                urljoin(str(response.url), location),
            )


_PLAYWRIGHT_AVAILABLE: bool | None = None

# Screencast tuning.
# Defaults below; each is overridable through the config store (env keys).
_DEFAULT_FRAME_QUALITY = 60
_DEFAULT_WIDTH = 1280
_DEFAULT_HEIGHT = 800
_DEFAULT_BROWSER_VERSION = "147.0.0.0"
_CHROME_VERSION_CACHE: str | None = None


def _cfg(key: str, default: str) -> str:
    try:
        from cyrene.platform.config_store import get_env
        return str(get_env(key, default) or default)
    except Exception:
        return default


def _cfg_int(key: str, default: int) -> int:
    try:
        return int(_cfg(key, str(default)))
    except (ValueError, TypeError):
        return default


def _headless_default() -> bool:
    """Normal (non-takeover) headed/headless mode. Default headless; the takeover
    flow temporarily restarts headed regardless."""
    return _cfg("CYRENE_BROWSER_HEADLESS", "1").strip().lower() not in ("0", "false", "no", "off")


def _frame_quality() -> int:
    return _cfg_int("CYRENE_BROWSER_SCREENCAST_QUALITY", _DEFAULT_FRAME_QUALITY)


def _viewport() -> dict[str, int]:
    return {
        "width": _cfg_int("CYRENE_BROWSER_WIDTH", _DEFAULT_WIDTH),
        "height": _cfg_int("CYRENE_BROWSER_HEIGHT", _DEFAULT_HEIGHT),
    }


def _ua_platform() -> str:
    system = platform.system().lower()
    if system == "windows":
        return "Windows NT 10.0; Win64; x64"
    if system == "linux":
        return "X11; Linux x86_64"
    return "Macintosh; Intel Mac OS X 10_15_7"


def _browser_user_agent(chromium_version: str | None = None) -> str:
    """Return a desktop Chrome UA instead of Playwright's HeadlessChrome UA.

    Some sites route ``HeadlessChrome/...`` to generic "upgrade your browser"
    pages even when the bundled Chromium version is current.
    """
    override = _cfg("CYRENE_BROWSER_USER_AGENT", "").strip()
    if override:
        return override
    version = (chromium_version or "").strip() or _DEFAULT_BROWSER_VERSION
    return (
        f"Mozilla/5.0 ({_ua_platform()}) AppleWebKit/537.36 "
        f"(KHTML, like Gecko) Chrome/{version} Safari/537.36"
    )


def _browser_locale() -> str:
    override = _cfg("CYRENE_BROWSER_LOCALE", "").strip()
    return override or locale_tag()


def _browser_accept_language() -> str:
    override = _cfg("CYRENE_BROWSER_ACCEPT_LANGUAGE", "").strip()
    if override:
        return override
    locale_override = _cfg("CYRENE_BROWSER_LOCALE", "").strip()
    if locale_override:
        primary = locale_override.replace("_", "-").split("-", 1)[0]
        return f"{locale_override},{primary};q=0.9"
    return accept_language()


def browser_runtime_unavailable_message(exc: Exception | str | None = None) -> str:
    """Return a localized browser-runtime error without exposing diagnostics."""
    base = localized(
        "Cyrene browser runtime is unavailable.",
        "Cyrene 浏览器运行时不可用。",
    )
    if exc is not None and str(exc).strip():
        logger.debug("Browser runtime unavailable: %s", exc)
    return base


def browser_runtime_available() -> bool:
    """Return whether the optional Playwright runtime can be imported."""
    return _ensure_playwright() is not None


def electron_browser_available() -> bool:
    """Select the shared native browser (Electron or Android), without profile fallback."""
    from cyrene.platform.native_browser import native_browser_host

    return native_browser_host.selected or bool(os.environ.get("CYRENE_ELECTRON_RPC_PORT") and os.environ.get("CYRENE_ELECTRON_RPC_TOKEN"))


def _electron_browser_failure(exc: Exception | str, **extra: Any) -> dict[str, Any]:
    """Return an Electron browser error without switching to another runtime."""
    logger.debug("Electron browser operation failed: %s", exc)
    from cyrene.platform.native_browser import native_browser_host

    if native_browser_host.selected:
        return {"ok": False, "error": _l("The Android browser is unavailable. Keep Cyrene open and try again.",
                                         "Android 浏览器暂不可用，请保持 Cyrene 打开后重试。"),
                "code": "BROWSER_RUNTIME_UNAVAILABLE", **extra}
    return {
        "ok": False,
        "error": _l(
            "The Electron desktop browser is unavailable.",
            "Electron 桌面浏览器不可用。",
        ),
        "code": "BROWSER_RUNTIME_UNAVAILABLE",
        **extra,
    }


_ACTIVE_NATIVE_ROUNDS_LOCK = threading.Lock()
_ACTIVE_NATIVE_ROUNDS: set[tuple[str, str]] = set()
_NON_TRACKING_NATIVE_METHODS = frozenset({"finishRound", "closeSession", "clearStorage", "state"})


def has_active_native_round(session_id: str, round_id: str) -> bool:
    sid = str(session_id or "").strip()
    rid = str(round_id or "").strip()
    if not sid or not rid:
        return False
    with _ACTIVE_NATIVE_ROUNDS_LOCK:
        return (sid, rid) in _ACTIVE_NATIVE_ROUNDS


async def _electron_browser_rpc(
    method: str,
    args: dict[str, Any] | None = None,
    *,
    timeout: float = 45.0,
    session_id: str | None = None,
    round_id: str | None = None,
) -> dict[str, Any]:
    port = str(os.environ.get("CYRENE_ELECTRON_RPC_PORT") or "").strip()
    token = str(os.environ.get("CYRENE_ELECTRON_RPC_TOKEN") or "").strip()
    url = f"http://127.0.0.1:{port}/browser/rpc"
    current_session_id, current_round_id = _active_plugin_run_identity()
    rpc_session_id = current_session_id if session_id is None else str(session_id or "").strip()
    rpc_round_id = current_round_id if round_id is None else str(round_id or "").strip()
    if rpc_session_id and rpc_round_id and method not in _NON_TRACKING_NATIVE_METHODS:
        with _ACTIVE_NATIVE_ROUNDS_LOCK:
            _ACTIVE_NATIVE_ROUNDS.add((rpc_session_id, rpc_round_id))
    payload = {
        "method": method,
        "sessionId": rpc_session_id,
        "roundId": rpc_round_id,
        "args": args or {},
    }
    from cyrene.platform.native_browser import native_browser_host

    if native_browser_host.selected:
        return await native_browser_host.request(payload, timeout)
    if not port or not token:
        raise RuntimeError("Electron browser RPC is unavailable.")
    async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
        response = await client.post(
            url,
            headers={"X-Cyrene-Token": token, "Content-Type": "application/json"},
            content=json.dumps(payload),
        )
        response.raise_for_status()
        data = response.json()
    if not isinstance(data, dict):
        raise RuntimeError("Electron browser RPC returned a non-object response.")
    return data


async def close_electron_browser_session(session_id: str) -> dict[str, Any]:
    """Close the Electron tabs owned by one conversation without clearing login data."""
    normalized_session_id = str(session_id or "").strip()
    if normalized_session_id:
        with _ACTIVE_NATIVE_ROUNDS_LOCK:
            _ACTIVE_NATIVE_ROUNDS.difference_update(
                {item for item in _ACTIVE_NATIVE_ROUNDS if item[0] == normalized_session_id}
            )
    if not electron_browser_available():
        return {"ok": True, "sessionId": normalized_session_id, "closed": False}
    return _sanitize_browser_result(
        await _electron_browser_rpc(
            "closeSession",
            {},
            timeout=10.0,
            session_id=normalized_session_id,
            round_id="",
        ),
        "The browser session could not be closed.",
        "无法关闭浏览器会话。",
    )


async def clear_browser_data(profile_directory: str | Path) -> dict[str, Any]:
    """Close both browser implementations and erase their shared login state."""
    with _ACTIVE_NATIVE_ROUNDS_LOCK:
        _ACTIVE_NATIVE_ROUNDS.clear()
    electron_cleared = False
    if electron_browser_available():
        result = await _electron_browser_rpc(
            "clearStorage",
            {},
            timeout=20.0,
            session_id="",
            round_id="",
        )
        if result.get("ok") is False:
            logger.warning("Electron browser data reset failed: %s", result.get("error"))
            raise RuntimeError(
                _l(
                    "Could not clear the Electron browser data.",
                    "无法清除 Electron 浏览器数据。",
                )
            )
        electron_cleared = True

    await close_session()
    await asyncio.to_thread(
        shutil.rmtree,
        Path(profile_directory).expanduser(),
        True,
    )
    return {"ok": True, "electron": electron_cleared, "playwright": True}


async def finish_electron_browser_round(session_id: str, round_id: str) -> dict[str, Any]:
    """Finalize tabs created by one agent run while preserving one reusable tab."""
    normalized_session_id = str(session_id or "").strip()
    normalized_round_id = str(round_id or "").strip()
    if normalized_session_id and normalized_round_id:
        with _ACTIVE_NATIVE_ROUNDS_LOCK:
            _ACTIVE_NATIVE_ROUNDS.discard((normalized_session_id, normalized_round_id))
    if not electron_browser_available() or not normalized_round_id:
        return {
            "ok": True,
            "sessionId": normalized_session_id,
            "roundId": normalized_round_id,
            "closedTabIds": [],
        }
    return _sanitize_browser_result(
        await _electron_browser_rpc(
            "finishRound",
            {},
            timeout=10.0,
            session_id=normalized_session_id,
            round_id=normalized_round_id,
        ),
        "The browser round could not be finalized.",
        "无法完成浏览器轮次。",
    )


async def electron_current_url() -> str:
    """Best-effort current URL for the Electron-hosted browser tab."""
    if not electron_browser_available():
        return ""
    state = await _electron_browser_rpc("state", {}, timeout=10.0)
    active = state.get("activeTab") if isinstance(state, dict) else None
    if isinstance(active, dict):
        return str(active.get("url") or "")
    return ""


def validate_screenshot_file(path: str) -> dict[str, int | str]:
    """Require a non-empty, decodable PNG before exposing a screenshot path."""
    screenshot_path = Path(path)
    if not screenshot_path.is_file():
        raise ValueError("screenshot file does not exist")
    size = screenshot_path.stat().st_size
    if size <= 0:
        raise ValueError("screenshot file is empty")
    try:
        image_module = importlib.import_module("PIL.Image")
        with image_module.open(screenshot_path) as image:
            image_format = str(image.format or "").upper()
            width, height = image.size
            if image_format != "PNG":
                raise ValueError(f"expected PNG format, got {image_format or 'unknown'}")
            if width <= 0 or height <= 0:
                raise ValueError("screenshot has invalid dimensions")
            image.verify()
        with image_module.open(screenshot_path) as decoded:
            decoded.load()
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"screenshot PNG cannot be decoded: {exc}") from exc
    return {"format": "PNG", "size": size, "width": width, "height": height}


_BROWSER_INSPECT_JS = r"""
(function(maxArg, textArg) {
  const maxElements = Math.max(1, Math.min(200, Number(maxArg) || 80));
  const textLimit = Math.max(20, Math.min(500, Number(textArg) || 160));
  const viewportW = window.innerWidth || document.documentElement.clientWidth || 0;
  const viewportH = window.innerHeight || document.documentElement.clientHeight || 0;
  // data-cyrene-ref is shared with text-links and visible_link_matches, which
  // number independently. Clear every previous stamp so each snapshot's refs
  // are unique; stale refs on off-viewport elements made click_ref resolve
  // the wrong (document-order-first) element.
  for (const el of document.querySelectorAll('[data-cyrene-ref]')) {
    el.removeAttribute('data-cyrene-ref');
  }
  const candidates = [
    ...Array.from(document.querySelectorAll('input,textarea,select,button,a[href],[contenteditable="true"],[role="textbox"],[role="searchbox"],[role="combobox"],[role="button"],[role="link"],[tabindex]')),
    ...Array.from(document.querySelectorAll('summary,label,[role],img,video,section,article,div,span')),
  ];
  const seen = new Set();
  const out = [];
  const clean = (value, limit = textLimit) => String(value || '').replace(/\s+/g, ' ').trim().slice(0, limit);
  const cssEscape = (value) => {
    if (window.CSS && typeof window.CSS.escape === 'function') return window.CSS.escape(value);
    return String(value).replace(/[^a-zA-Z0-9_-]/g, '\\$&');
  };
  const roleOf = (el, tag) => {
    const explicit = clean(el.getAttribute('role'), 60);
    if (explicit) return explicit;
    if (tag === 'a' && el.href) return 'link';
    if (tag === 'button') return 'button';
    if (tag === 'input') {
      const type = String(el.getAttribute('type') || 'text').toLowerCase();
      if (type === 'button' || type === 'submit' || type === 'reset') return 'button';
      if (type === 'file') return 'file-upload';
      return 'textbox';
    }
    if (tag === 'textarea') return 'textbox';
    if (tag === 'select') return 'combobox';
    if (tag === 'img') return 'img';
    if (el.isContentEditable) return 'textbox';
    return '';
  };
  const selectorFor = (el, tag, index) => {
    const id = clean(el.id, 120);
    if (id) return '#' + cssEscape(id);
    const testId = clean(el.getAttribute('data-testid') || el.getAttribute('data-test') || el.getAttribute('data-cy'), 120);
    if (testId) return tag + '[data-testid="' + testId.replace(/"/g, '\\"') + '"]';
    const href = clean(el.getAttribute('href'), 180);
    if (tag === 'a' && href) return 'a[href="' + href.replace(/"/g, '\\"') + '"]';
    return '[data-cyrene-ref="' + index + '"]';
  };
  const interactiveRect = (el) => {
    if (el.hidden || el.closest('[hidden],[inert],[aria-hidden="true"]')) return null;
    if (typeof el.checkVisibility === 'function' && !el.checkVisibility({
      checkOpacity: true,
      checkVisibilityCSS: true,
      contentVisibilityAuto: true,
    })) return null;
    for (let node = el; node instanceof Element; node = node.parentElement) {
      if (node.hidden || node.hasAttribute('inert')
          || String(node.getAttribute('aria-hidden') || '').toLowerCase() === 'true') return null;
      const style = window.getComputedStyle(node);
      if (!style || style.display === 'none' || style.visibility === 'hidden' || style.visibility === 'collapse'
          || style.contentVisibility === 'hidden' || Number(style.opacity) <= 0.001) return null;
    }
    const rect = el.getBoundingClientRect();
    if (!rect || rect.width <= 0 || rect.height <= 0) return null;
    const left = Math.max(0, rect.left);
    const top = Math.max(0, rect.top);
    const right = Math.min(viewportW, rect.right);
    const bottom = Math.min(viewportH, rect.bottom);
    if (right <= left || bottom <= top) return null;
    const insetX = Math.min(1, (right - left) / 4);
    const insetY = Math.min(1, (bottom - top) / 4);
    const points = [
      [(left + right) / 2, (top + bottom) / 2],
      [left + insetX, top + insetY],
      [right - insetX, top + insetY],
      [left + insetX, bottom - insetY],
      [right - insetX, bottom - insetY],
    ];
    const hittable = points.some(([x, y]) => {
      const hits = typeof document.elementsFromPoint === 'function'
        ? document.elementsFromPoint(x, y)
        : [document.elementFromPoint(x, y)].filter(Boolean);
      return hits.some((hit) => hit === el || el.contains(hit));
    });
    return hittable ? rect : null;
  };
  for (const el of candidates) {
    if (!(el instanceof Element) || seen.has(el)) continue;
    seen.add(el);
    const rect = interactiveRect(el);
    if (!rect) continue;
    const tag = String(el.tagName || '').toLowerCase();
    const role = roleOf(el, tag);
    const disabled = el.matches(':disabled') || String(el.getAttribute('aria-disabled') || '').toLowerCase() === 'true';
    const style = window.getComputedStyle(el);
    const interactive = !disabled && (
      ['a', 'button', 'input', 'textarea', 'select', 'summary'].includes(tag)
      || el.isContentEditable || el.tabIndex >= 0 || typeof el.onclick === 'function'
      || ['button', 'link', 'textbox', 'searchbox', 'combobox', 'checkbox', 'radio', 'switch', 'menuitem', 'tab'].includes(role)
      || (style && style.cursor === 'pointer')
    );
    const inputType = tag === 'input' ? clean(el.getAttribute('type') || 'text', 40).toLowerCase() : '';
    const text = tag === 'input' || tag === 'textarea'
      ? (inputType === 'password' ? '' : clean(el.value))
      : clean(el.innerText || el.textContent || el.getAttribute('value') || el.getAttribute('title') || el.getAttribute('alt'));
    const ariaLabel = clean(el.getAttribute('aria-label') || el.getAttribute('title') || el.getAttribute('alt'));
    const placeholder = clean(el.getAttribute('placeholder'));
    const href = el.href ? String(el.href) : clean(el.getAttribute('href'), 300);
    const src = el.currentSrc || el.src || clean(el.getAttribute('src'), 300);
    const interesting = role || href || placeholder || ariaLabel || tag === 'img' || tag === 'input' || tag === 'textarea' || tag === 'select' || text.length >= 2;
    if (!interesting) continue;
    const ref = 'e' + (out.length + 1);
    el.setAttribute('data-cyrene-ref', String(out.length + 1));
    out.push({
      ref,
      tag,
      role,
      visible: true,
      interactive,
      disabled,
      inputType,
      accept: tag === 'input' ? clean(el.getAttribute('accept'), 240) : '',
      multiple: tag === 'input' && el.hasAttribute('multiple'),
      text,
      ariaLabel,
      placeholder,
      href,
      src: tag === 'img' ? src : '',
      alt: tag === 'img' ? clean(el.getAttribute('alt')) : '',
      selector: selectorFor(el, tag, out.length + 1),
      rect: { x: Math.round(rect.left), y: Math.round(rect.top), w: Math.round(rect.width), h: Math.round(rect.height) },
    });
    if (out.length >= maxElements) break;
  }
  return {
    ok: true,
    url: location.href,
    title: document.title || '',
    text: clean(Array.from(new Set(out.map((item) => item.text).filter(Boolean))).join(' '), 2000),
    viewport: { width: viewportW, height: viewportH, scrollX: window.scrollX || 0, scrollY: window.scrollY || 0 },
    elements: out,
  };
})
"""


_BROWSER_FIND_JS = r"""
(function(modeArg, valueArg, exactArg, visibleOnlyArg) {
  const mode = String(modeArg || 'selector');
  const value = String(valueArg || '');
  const exact = exactArg === true;
  const visibleOnly = visibleOnlyArg !== false;
  const norm = (v) => String(v || '').replace(/\s+/g, ' ').trim();
  const isVisible = (el) => {
    if (!(el instanceof Element)) return false;
    const style = window.getComputedStyle(el);
    if (!style || style.display === 'none' || style.visibility === 'hidden' || Number(style.opacity) === 0) return false;
    const r = el.getBoundingClientRect();
    return !!r && r.width > 0 && r.height > 0;
  };
  let el = null;
  if (mode === 'ref') {
    const n = value.replace(/^e/i, '');
    el = document.querySelector('[data-cyrene-ref="' + n.replace(/"/g, '\\"') + '"]');
  } else if (mode === 'text') {
    const needle = norm(value).toLowerCase();
    const nodes = Array.from(document.querySelectorAll('a,button,input,textarea,select,[role],[tabindex],label,summary,[contenteditable="true"],div,span,section,article'));
    el = nodes.find((node) => {
      if (visibleOnly && !isVisible(node)) return false;
      const hay = norm(node.innerText || node.textContent || node.getAttribute('aria-label') || node.getAttribute('title') || node.getAttribute('placeholder') || node.getAttribute('value')).toLowerCase();
      return exact ? hay === needle : hay.includes(needle);
    }) || null;
  } else {
    el = document.querySelector(value);
  }
  if (!el) return { ok: false, code: 'TARGET_NOT_FOUND' };
  if (visibleOnly && !isVisible(el)) return { ok: false, code: 'TARGET_NOT_VISIBLE' };
  el.scrollIntoView({ block: 'center', inline: 'center' });
  const r = el.getBoundingClientRect();
  if (!r || r.width <= 0 || r.height <= 0) return { ok: false, code: 'TARGET_NOT_VISIBLE' };
  return {
    ok: true,
    x: Math.round(r.left + r.width / 2),
    y: Math.round(r.top + r.height / 2),
    box: { x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height) },
    tag: String(el.tagName || '').toLowerCase(),
    inputType: String(el.getAttribute && el.getAttribute('type') || '').toLowerCase(),
    accept: String(el.getAttribute && el.getAttribute('accept') || ''),
    multiple: !!(el.hasAttribute && el.hasAttribute('multiple')),
  };
})
"""


# Supplemental collectors used only after the historical top-document path.
# Keeping these separate makes ordinary-page snapshot and target behavior
# byte-for-byte compatible with the existing implementation.
_BROWSER_SHADOW_INSPECT_JS = r"""
(function(maxArg, textArg, startArg) {
  const maxElements = Math.max(0, Math.min(200, Number(maxArg) || 0));
  const textLimit = Math.max(20, Math.min(500, Number(textArg) || 160));
  const startIndex = Math.max(0, Number(startArg) || 0);
  const clean = (value, limit = textLimit) => String(value || '').replace(/\s+/g, ' ').trim().slice(0, limit);
  const roots = [];
  const pending = [document];
  for (let index = 0; index < pending.length; index += 1) {
    const root = pending[index];
    for (const node of Array.from(root.querySelectorAll ? root.querySelectorAll('*') : [])) {
      if (node.shadowRoot && !pending.includes(node.shadowRoot)) {
        pending.push(node.shadowRoot);
        roots.push(node.shadowRoot);
      }
    }
  }
  const deepPoint = (x, y) => {
    let hit = document.elementFromPoint ? document.elementFromPoint(x, y) : null;
    while (hit && hit.shadowRoot && typeof hit.shadowRoot.elementFromPoint === 'function') {
      const nested = hit.shadowRoot.elementFromPoint(x, y);
      if (!nested || nested === hit) break;
      hit = nested;
    }
    return hit;
  };
  const roleOf = (el, tag) => {
    const explicit = clean(el.getAttribute('role'), 60);
    if (explicit) return explicit;
    if (tag === 'a' && el.href) return 'link';
    if (tag === 'button') return 'button';
    if (tag === 'input') return String(el.type || '').toLowerCase() === 'file' ? 'file-upload' : 'textbox';
    if (tag === 'textarea') return 'textbox';
    if (tag === 'select') return 'combobox';
    if (tag === 'img') return 'img';
    if (el.isContentEditable) return 'textbox';
    return '';
  };
  const selectors = [
    'input,textarea,select,button,a[href],[contenteditable="true"],[role],[tabindex]',
    'summary,label,img,video,section,article,div,span',
  ];
  const out = [];
  const seen = new Set();
  for (const root of roots) {
    for (const el of selectors.flatMap((selector) => Array.from(root.querySelectorAll(selector)))) {
      if (!(el instanceof Element) || seen.has(el)) continue;
      seen.add(el);
      const style = getComputedStyle(el);
      const rect = el.getBoundingClientRect();
      if (!style || style.display === 'none' || style.visibility === 'hidden' || Number(style.opacity) === 0
          || !rect || rect.width <= 0 || rect.height <= 0) continue;
      const x = Math.max(0, rect.left) + Math.max(0, Math.min(innerWidth, rect.right) - Math.max(0, rect.left)) / 2;
      const y = Math.max(0, rect.top) + Math.max(0, Math.min(innerHeight, rect.bottom) - Math.max(0, rect.top)) / 2;
      const hit = deepPoint(x, y);
      if (!hit || (hit !== el && !el.contains(hit))) continue;
      const tag = String(el.tagName || '').toLowerCase();
      const role = roleOf(el, tag);
      const inputType = tag === 'input' ? clean(el.getAttribute('type') || 'text', 40).toLowerCase() : '';
      const text = tag === 'input' || tag === 'textarea'
        ? (inputType === 'password' ? '' : clean(el.value))
        : clean(el.innerText || el.textContent || el.getAttribute('value') || el.getAttribute('title') || el.getAttribute('alt'));
      const ariaLabel = clean(el.getAttribute('aria-label') || el.getAttribute('title') || el.getAttribute('alt'));
      const placeholder = clean(el.getAttribute('placeholder'));
      const href = el.href ? String(el.href) : clean(el.getAttribute('href'), 300);
      if (!(role || href || placeholder || ariaLabel || ['img', 'input', 'textarea', 'select'].includes(tag) || text.length >= 2)) continue;
      const refNumber = startIndex + out.length + 1;
      el.setAttribute('data-cyrene-ref', String(refNumber));
      out.push({
        ref: 'e' + refNumber, tag, role, visible: true,
        interactive: !el.disabled && (['a','button','input','textarea','select','summary'].includes(tag) || el.isContentEditable || el.tabIndex >= 0),
        disabled: !!el.disabled || String(el.getAttribute('aria-disabled') || '').toLowerCase() === 'true',
        inputType,
        accept: tag === 'input' ? clean(el.getAttribute('accept'), 240) : '',
        multiple: tag === 'input' && el.hasAttribute('multiple'),
        text, ariaLabel, placeholder, href,
        src: tag === 'img' ? String(el.currentSrc || el.src || '') : '',
        alt: tag === 'img' ? clean(el.getAttribute('alt')) : '',
        selector: '[data-cyrene-ref="' + refNumber + '"]',
        rect: {x: Math.round(rect.left), y: Math.round(rect.top), w: Math.round(rect.width), h: Math.round(rect.height)},
        shadowDepth: 1,
      });
      if (out.length >= maxElements) break;
    }
    if (out.length >= maxElements) break;
  }
  return {ok: true, url: location.href, title: document.title || '', elements: out};
})
"""


_BROWSER_NESTED_FIND_JS = r"""
(function(modeArg, valueArg, exactArg, visibleOnlyArg, includeLightDomArg) {
  const mode = String(modeArg || 'selector');
  const value = String(valueArg || '');
  const exact = exactArg === true;
  const visibleOnly = visibleOnlyArg !== false;
  const roots = [document];
  for (let index = 0; index < roots.length; index += 1) {
    for (const node of Array.from(roots[index].querySelectorAll ? roots[index].querySelectorAll('*') : [])) {
      if (node.shadowRoot && !roots.includes(node.shadowRoot)) roots.push(node.shadowRoot);
    }
  }
  const selected = includeLightDomArg === true ? roots : roots.slice(1);
  const queryOne = (selector) => {
    for (const root of selected) {
      const found = root.querySelector ? root.querySelector(selector) : null;
      if (found) return found;
    }
    return null;
  };
  const norm = (input) => String(input || '').replace(/\s+/g, ' ').trim();
  let el = null;
  if (mode === 'ref') {
    const number = value.replace(/^e/i, '').replace(/"/g, '\\"');
    el = queryOne('[data-cyrene-ref="' + number + '"]');
  } else if (mode === 'text') {
    const needle = norm(value).toLowerCase();
    const nodes = selected.flatMap((root) => Array.from(root.querySelectorAll('a,button,input,textarea,select,[role],[tabindex],label,summary,[contenteditable="true"],div,span,section,article')));
    el = nodes.find((node) => {
      const style = getComputedStyle(node);
      const rect = node.getBoundingClientRect();
      if (visibleOnly && (!style || style.display === 'none' || style.visibility === 'hidden' || !rect || rect.width <= 0 || rect.height <= 0)) return false;
      const haystack = norm(node.innerText || node.textContent || node.getAttribute('aria-label') || node.getAttribute('title') || node.getAttribute('placeholder') || node.getAttribute('value')).toLowerCase();
      return exact ? haystack === needle : haystack.includes(needle);
    }) || null;
  } else {
    el = queryOne(value);
  }
  if (!el) return {ok: false, code: 'TARGET_NOT_FOUND'};
  const style = getComputedStyle(el);
  const rect = el.getBoundingClientRect();
  if (visibleOnly && (!style || style.display === 'none' || style.visibility === 'hidden' || !rect || rect.width <= 0 || rect.height <= 0)) return {ok: false, code: 'TARGET_NOT_VISIBLE'};
  el.scrollIntoView({block: 'center', inline: 'center'});
  const settled = el.getBoundingClientRect();
  return {
    ok: true,
    x: Math.round(settled.left + settled.width / 2),
    y: Math.round(settled.top + settled.height / 2),
    box: {x: Math.round(settled.left), y: Math.round(settled.top), w: Math.round(settled.width), h: Math.round(settled.height)},
    tag: String(el.tagName || '').toLowerCase(),
    inputType: String(el.getAttribute && el.getAttribute('type') || '').toLowerCase(),
    accept: String(el.getAttribute && el.getAttribute('accept') || ''),
    multiple: !!(el.hasAttribute && el.hasAttribute('multiple')),
  };
})
"""


_BROWSER_SCROLL_REF_TARGET_JS = r"""(target, [dx, dy, probeId]) => {
    const root = document.scrollingElement || document.documentElement;
    const canMove = (el) => {
        if (!(el instanceof Element)) return false;
        const style = getComputedStyle(el);
        const overflowX = style.overflowX || style.overflow;
        const overflowY = style.overflowY || style.overflow;
        const scrollableX = el === root || /^(auto|scroll|overlay)$/.test(overflowX);
        const scrollableY = el === root || /^(auto|scroll|overlay)$/.test(overflowY);
        const canX = dx > 0 ? scrollableX && el.scrollLeft + el.clientWidth < el.scrollWidth - 1 : dx < 0 && scrollableX && el.scrollLeft > 1;
        const canY = dy > 0 ? scrollableY && el.scrollTop + el.clientHeight < el.scrollHeight - 1 : dy < 0 && scrollableY && el.scrollTop > 1;
        return canX || canY;
    };
    const parentOf = (el) => el.parentElement || (el.getRootNode && el.getRootNode().host) || null;
    while (target && !canMove(target)) target = parentOf(target);
    if (!target && canMove(root)) target = root;
    if (!target) return {found: false};
    target.setAttribute('data-cyrene-scroll-probe', probeId);
    return {found: true, tag: String(target.tagName || '').toLowerCase(), id: String(target.id || ''), ref: String(target.getAttribute('data-cyrene-ref') || ''), scrollLeft: Number(target.scrollLeft || 0), scrollTop: Number(target.scrollTop || 0)};
}"""


_BROWSER_SCROLL_POINT_TARGET_JS = r"""([x, y, dx, dy, probeId]) => {
    const root = document.scrollingElement || document.documentElement;
    const canMove = (el) => {
        if (!(el instanceof Element)) return false;
        const style = getComputedStyle(el);
        const overflowX = style.overflowX || style.overflow;
        const overflowY = style.overflowY || style.overflow;
        const scrollableX = el === root || /^(auto|scroll|overlay)$/.test(overflowX);
        const scrollableY = el === root || /^(auto|scroll|overlay)$/.test(overflowY);
        const canX = dx > 0
            ? scrollableX && el.scrollLeft + el.clientWidth < el.scrollWidth - 1
            : dx < 0 && scrollableX && el.scrollLeft > 1;
        const canY = dy > 0
            ? scrollableY && el.scrollTop + el.clientHeight < el.scrollHeight - 1
            : dy < 0 && scrollableY && el.scrollTop > 1;
        return canX || canY;
    };
    const parentOf = (el) => el.parentElement || (el.getRootNode && el.getRootNode().host) || null;
    let target = document.elementFromPoint(x, y);
    while (target && !canMove(target)) target = parentOf(target);
    if (!target && canMove(root)) target = root;
    if (!target) return {found: false};
    target.setAttribute('data-cyrene-scroll-probe', probeId);
    return {
        found: true,
        tag: String(target.tagName || '').toLowerCase(),
        id: String(target.id || ''),
        ref: String(target.getAttribute('data-cyrene-ref') || ''),
        scrollLeft: Number(target.scrollLeft || 0),
        scrollTop: Number(target.scrollTop || 0),
    };
}"""


_BROWSER_SCROLL_RESULT_JS = r"""(probeId) => {
    const roots = [document];
    let target = null;
    for (let index = 0; index < roots.length && !target; index += 1) {
        const root = roots[index];
        target = root.querySelector(`[data-cyrene-scroll-probe="${CSS.escape(probeId)}"]`);
        for (const node of Array.from(root.querySelectorAll ? root.querySelectorAll('*') : [])) {
            if (node.shadowRoot && !roots.includes(node.shadowRoot)) roots.push(node.shadowRoot);
        }
    }
    if (!target) return {found: false};
    const result = {
        found: true,
        scrollLeft: Number(target.scrollLeft || 0),
        scrollTop: Number(target.scrollTop || 0),
    };
    target.removeAttribute('data-cyrene-scroll-probe');
    return result;
}"""


_BROWSER_TEXT_LINKS_JS = r"""
(function(maxArg, textArg) {
  const maxLinks = Math.max(1, Math.min(200, Number(maxArg) || 120));
  const textLimit = Math.max(20, Math.min(500, Number(textArg) || 200));
  const clean = (value) => String(value || '').replace(/\s+/g, ' ').trim().slice(0, textLimit);
  for (const el of document.querySelectorAll('[data-cyrene-ref]')) {
    el.removeAttribute('data-cyrene-ref');
  }
  const seen = new Set();
  const links = [];
  for (const el of Array.from(document.querySelectorAll('a[href]'))) {
    const style = window.getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    if (!style || style.display === 'none' || style.visibility === 'hidden' || Number(style.opacity) === 0) continue;
    if (!rect || rect.width <= 0 || rect.height <= 0) continue;
    const imageAlt = Array.from(el.querySelectorAll('img[alt]')).map((img) => img.getAttribute('alt') || '').join(' ');
    const text = clean(el.innerText || el.getAttribute('aria-label') || el.getAttribute('title') || imageAlt);
    if (!text) continue;
    let url = '';
    try { url = new URL(el.getAttribute('href') || '', location.href).href; } catch (_) { continue; }
    if (!/^https?:/i.test(url)) continue;
    const key = text + '\n' + url;
    if (seen.has(key)) continue;
    seen.add(key);
    const ref = 'e' + (links.length + 1);
    el.setAttribute('data-cyrene-ref', String(links.length + 1));
    links.push({ ref, text, url });
    if (links.length >= maxLinks) break;
  }
  return links;
})
"""


async def _emit_electron_frame(action: str, result: dict[str, Any], *, target: str | None = None, box: Any = None) -> None:
    """Publish the same lightweight browser_frame metadata for Electron tabs."""
    try:
        from cyrene.observability import debug

        session_id, round_id = _active_plugin_run_identity()
        norm_box = None
        if isinstance(box, dict) and box:
            norm_box = {
                "x": box.get("x", 0),
                "y": box.get("y", 0),
                "w": box.get("w", box.get("width", 0)),
                "h": box.get("h", box.get("height", 0)),
            }
        await debug.publish_event({
            "type": "browser_frame",
            "session_id": session_id,
            "round_id": round_id,
            "url": str(result.get("url") or ""),
            "title": str(result.get("title") or ""),
            "action": action,
            "target": target,
            "box": norm_box,
            "ts": time.time(),
        })
    except Exception:
        logger.debug("electron browser_frame emit failed", exc_info=True)


async def _detect_chromium_version(chromium: Any) -> str:
    """Best-effort Chromium version lookup from the Playwright executable."""
    global _CHROME_VERSION_CACHE
    if _CHROME_VERSION_CACHE:
        return _CHROME_VERSION_CACHE
    executable = str(getattr(chromium, "executable_path", "") or "").strip()
    if not executable:
        return ""
    try:
        proc = await asyncio.create_subprocess_exec(
            executable,
            "--version",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=5)
        text = (stdout or b"").decode("utf-8", errors="ignore") + " " + (stderr or b"").decode("utf-8", errors="ignore")
        match = re.search(r"(\d+\.\d+\.\d+\.\d+)", text)
        if match:
            _CHROME_VERSION_CACHE = match.group(1)
            return _CHROME_VERSION_CACHE
    except Exception:
        logger.debug("Chromium version detection failed", exc_info=True)
    return ""


# ---------------------------------------------------------------------------
# HTML → text extraction (stdlib, no external deps)
# ---------------------------------------------------------------------------

class _HTMLToText(HTMLParser):
    """Convert HTML to readable plain text."""

    def __init__(self) -> None:
        super().__init__()
        self._result: list[str] = []
        self._skip = False
        self._block_tags = {"p", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "div", "section", "blockquote", "pre"}

    def handle_starttag(self, tag: str, _attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style", "noscript"):
            self._skip = True
        if tag in self._block_tags and self._result and not self._result[-1].endswith("\n"):
            self._result.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style", "noscript"):
            self._skip = False
        if tag in self._block_tags and self._result and not self._result[-1].endswith("\n"):
            self._result.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        text = re.sub(r"\s+", " ", data).strip()
        if text:
            self._result.append(text)

    def text(self) -> str:
        raw = "".join(self._result)
        return re.sub(r"\n{3,}", "\n\n", raw).strip()


def _html_to_text(html: str, max_chars: int = 8000) -> str:
    parser = _HTMLToText()
    parser.feed(html)
    text = parser.text()
    if len(text) > max_chars:
        text = text[:max_chars] + "\n…[truncated]"
    return text


class _HTMLLinkExtractor(HTMLParser):
    """Extract readable anchor text and resolved HTTP(S) destinations."""

    def __init__(self, base_url: str, *, max_links: int = 120, text_limit: int = 200) -> None:
        super().__init__()
        self._base_url = base_url
        self._max_links = max(1, max_links)
        self._text_limit = max(20, text_limit)
        self._anchor: dict[str, Any] | None = None
        self._skip_depth = 0
        self._seen: set[tuple[str, str]] = set()
        self.links: list[dict[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attrs_map = {str(key).lower(): str(value or "") for key, value in attrs}
        if tag in ("script", "style", "noscript"):
            self._skip_depth += 1
            return
        if tag == "a" and self._anchor is None:
            self._anchor = {
                "href": attrs_map.get("href", ""),
                "label": attrs_map.get("aria-label", "") or attrs_map.get("title", ""),
                "chunks": [],
                "image_alt": "",
            }
        elif tag == "img" and self._anchor is not None:
            self._anchor["image_alt"] = attrs_map.get("alt", "")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style", "noscript"):
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if tag != "a" or self._anchor is None:
            return
        href = str(self._anchor.get("href") or "").strip()
        inner_text = " ".join(self._anchor.get("chunks") or [])
        text = re.sub(
            r"\s+",
            " ",
            inner_text or str(self._anchor.get("label") or "") or str(self._anchor.get("image_alt") or ""),
        ).strip()
        self._anchor = None
        if not href or not text or len(self.links) >= self._max_links:
            return
        resolved = urljoin(self._base_url, href)
        try:
            parsed = urlparse(resolved)
        except Exception:
            return
        if parsed.scheme not in ("http", "https"):
            return
        text = text[: self._text_limit]
        key = (text, resolved)
        if key in self._seen:
            return
        self._seen.add(key)
        self.links.append({"text": text, "url": resolved})

    def handle_data(self, data: str) -> None:
        if self._anchor is not None and self._skip_depth == 0:
            self._anchor["chunks"].append(data)


def _html_links(html: str, base_url: str, *, max_links: int = 120) -> list[dict[str, str]]:
    parser = _HTMLLinkExtractor(base_url, max_links=max_links)
    parser.feed(html)
    return parser.links


# ---------------------------------------------------------------------------
# Persistent browser session
# ---------------------------------------------------------------------------


class _BrowserSession:
    """A single, lazily-launched persistent Playwright context shared by all browser
    tools. One context, one page (for now); access is serialized by ``_action_lock``.

    ``_mode_lock`` guards mode switches (M3 takeover restart) because a persistent
    ``user_data_dir`` may only back one Chromium instance at a time.
    """

    def __init__(self) -> None:
        self._pw: Any = None
        self._context: Any = None
        self._page: Any = None
        self._mode: str = "headless"
        self._takeover_active = False
        self._takeover_session_id = ""
        self._closing_deliberately = False
        # User live-control (S3): the panel forwards mouse/keyboard over /ws/browser
        # and we inject it into the (headless) page via CDP. ``_user_window_open``
        # tracks a user-initiated native window (escape hatch for sites that block
        # headless) so closing it auto-returns to headless.
        self._user_control = False
        self._user_window_open = False
        # Set == agent is clear to act; cleared while the user holds live control,
        # so agent browser actions yield instead of fighting the user for the page.
        self._control_released = asyncio.Event()
        self._control_released.set()
        self._action_lock = asyncio.Lock()
        self._mode_lock = asyncio.Lock()
        self._last_agent_click_completed_at = 0.0
        self._latest_snapshot: dict[str, Any] | None = None
        # Screencast (M2): live JPEG frames fanned out to WebSocket subscribers.
        self._cdp: Any = None
        self._screencasting = False
        self._screencast_lock = asyncio.Lock()
        self._frame_subs: set[asyncio.Queue] = set()

    @property
    def profile_dir(self) -> str:
        from cyrene.config import DATA_DIR

        d = DATA_DIR / "browser_profile"
        d.mkdir(parents=True, exist_ok=True)
        return str(d)

    async def _ensure_started(self, *, headless: bool | None = None) -> None:
        if self._context is not None:
            return
        from playwright.async_api import async_playwright

        if headless is None:
            headless = _headless_default()
        self._pw = await async_playwright().start()
        self._context = await self._launch_persistent_context(headless=headless)
        pages = self._context.pages
        self._page = pages[0] if pages else await self._context.new_page()
        self._mode = "headless" if headless else "headed"

    async def _launch_persistent_context(self, *, headless: bool) -> Any:
        chromium_version = await _detect_chromium_version(self._pw.chromium)
        return await self._pw.chromium.launch_persistent_context(
            self.profile_dir,
            headless=headless,
            viewport=_viewport(),
            user_agent=_browser_user_agent(chromium_version),
            locale=_browser_locale(),
            extra_http_headers={"Accept-Language": _browser_accept_language()},
        )

    async def page(self) -> Any:
        if self._page is not None:
            return self._page
        await self._ensure_started()
        return self._page

    async def current_url(self) -> str:
        return self._safe_url()

    async def current_page_metadata(self) -> dict[str, str]:
        """Return the live page identity without exposing the Playwright page."""
        page = self._page
        if page is None:
            return {"url": "", "title": ""}
        try:
            title = await page.title()
        except Exception:
            title = ""
        return {"url": self._safe_url(), "title": str(title or "")}

    def _safe_url(self) -> str:
        """Read the current page URL without raising if the page/context is gone."""
        if self._page is None:
            return ""
        try:
            return self._page.url
        except Exception:
            return ""

    def _invalidate_snapshot(self) -> None:
        self._latest_snapshot = None

    def _snapshot_ref_entry(self, ref: str) -> dict[str, Any] | None:
        snapshot = self._latest_snapshot if isinstance(self._latest_snapshot, dict) else {}
        refs = snapshot.get("refs") if isinstance(snapshot.get("refs"), dict) else {}
        entry = refs.get(str(ref or "").lower())
        return entry if isinstance(entry, dict) else None

    async def _frame_offset(self, frame: Any, page: Any) -> tuple[float, float, float, float] | None:
        if frame is page.main_frame:
            return (0.0, 0.0, 1.0, 1.0)
        try:
            element = await frame.frame_element()
            box = await element.bounding_box()
            viewport = await frame.evaluate(
                "() => ({width: window.innerWidth || 1, height: window.innerHeight || 1})"
            )
        except Exception:
            return None
        if not box:
            return None
        width = max(1.0, float((viewport or {}).get("width") or 1))
        height = max(1.0, float((viewport or {}).get("height") or 1))
        return (
            float(box.get("x") or 0),
            float(box.get("y") or 0),
            float(box.get("width") or width) / width,
            float(box.get("height") or height) / height,
        )

    @staticmethod
    def _transform_frame_info(
        info: dict[str, Any], offset: tuple[float, float, float, float]
    ) -> dict[str, Any]:
        x_offset, y_offset, scale_x, scale_y = offset
        result = dict(info)
        if isinstance(info.get("x"), (int, float)):
            result["x"] = round(x_offset + float(info["x"]) * scale_x)
        if isinstance(info.get("y"), (int, float)):
            result["y"] = round(y_offset + float(info["y"]) * scale_y)
        box = info.get("box") if isinstance(info.get("box"), dict) else info.get("rect")
        if isinstance(box, dict):
            transformed = {
                "x": round(x_offset + float(box.get("x") or 0) * scale_x),
                "y": round(y_offset + float(box.get("y") or 0) * scale_y),
                "w": round(float(box.get("w", box.get("width", 0)) or 0) * scale_x),
                "h": round(float(box.get("h", box.get("height", 0)) or 0) * scale_y),
            }
            if "rect" in info:
                result["rect"] = transformed
            else:
                result["box"] = transformed
        return result

    # -- Login takeover (M3): headless <-> headed restart -------------------
    #
    # A persistent ``user_data_dir`` may only back one Chromium instance at a
    # time, so switching headless<->headed means fully closing the current
    # context before relaunching against the same profile. Cookies/localStorage
    # live on disk, so the agent stays authenticated after the user logs in.

    async def _relaunch(self, *, headless: bool, url: str = "") -> None:
        await self._teardown_screencast()
        if self._context is not None:
            self._closing_deliberately = True
            try:
                await self._context.close()
            except Exception:
                logger.warning("Failed to close old browser context before relaunch; profile may be locked", exc_info=True)
            finally:
                self._closing_deliberately = False
            self._context = None
            self._page = None
        if self._pw is None:
            from playwright.async_api import async_playwright
            self._pw = await async_playwright().start()
        self._context = await self._launch_persistent_context(headless=headless)
        pages = self._context.pages
        self._page = pages[0] if pages else await self._context.new_page()
        self._mode = "headless" if headless else "headed"
        if url:
            try:
                await self._page.goto(url, wait_until="domcontentloaded", timeout=30000)
            except Exception:
                logger.debug("relaunch goto failed for %s", url, exc_info=True)

    async def switch_to_headed(self, url: str = "") -> None:
        """Bring up a real, visible browser window for the user to log in.

        Screencast is torn down (it resumes in headless after the takeover), so
        the chat panel shows the takeover prompt rather than the login pixels.
        """
        async with self._mode_lock:
            await self._ensure_started()
            target = url or self._safe_url()
            await self._relaunch(headless=False, url=target)
            self._takeover_active = True
            self._takeover_session_id = _active_plugin_run_identity()[0]
            try:
                self._context.on("close", self._on_headed_close)
            except Exception:
                logger.warning("Failed to register takeover window close handler; takeover may stick", exc_info=True)
            try:
                await self._page.bring_to_front()
            except Exception:
                pass
            await self._os_focus()

    def _on_headed_close(self, *_args: Any) -> None:
        """User closed the takeover window manually (vs. our deliberate relaunch)."""
        if self._closing_deliberately:
            return
        if self._user_window_open:
            # User-initiated escape-hatch window: silently return to headless so the
            # in-panel live view keeps working without a dangling pending question.
            self._user_window_open = False
            try:
                asyncio.create_task(self._auto_return_headless())
            except Exception:
                pass
        elif self._takeover_active:
            try:
                asyncio.create_task(self._publish_takeover_cancelled())
            except Exception:
                pass

    async def _auto_return_headless(self) -> None:
        try:
            await self.end_takeover("")
        except Exception:
            logger.debug("auto return-to-headless failed", exc_info=True)
        try:
            from cyrene.observability import debug
            event = {"type": "browser_takeover_cancelled"}
            if self._takeover_session_id:
                event["session_id"] = self._takeover_session_id
            await debug.publish_event(event)
        except Exception:
            logger.warning("Failed to publish takeover-cancelled event; panel may stay stuck", exc_info=True)

    async def _publish_takeover_cancelled(self) -> None:
        self._takeover_active = False
        try:
            from cyrene.observability import debug
            event = {"type": "browser_takeover_cancelled"}
            if self._takeover_session_id:
                event["session_id"] = self._takeover_session_id
            await debug.publish_event(event)
        except Exception:
            logger.warning("Failed to publish takeover-cancelled event; panel may stay stuck", exc_info=True)

    async def end_takeover(self, url: str = "") -> None:
        """Return to headless after the user finished logging in, same profile."""
        async with self._mode_lock:
            # During takeover the user may be redirected from the original login
            # URL to a post-verification page. Preserve that current headed-page
            # URL when returning to the embedded view; use the original URL only
            # as a fallback if the headed page is already gone.
            target = self._safe_url() or url
            await self._relaunch(headless=_headless_default(), url=target)
            self._takeover_active = False
            self._user_window_open = False
            if self._frame_subs:
                async with self._screencast_lock:
                    if not self._screencasting:
                        await self._attach_screencast()

    async def open_user_window(self, url: str = "") -> None:
        """User-initiated native window — escape hatch for sites that block headless
        (e.g. reCAPTCHA). Unlike the agent takeover, no pending question is created;
        the user returns via ``close_user_window`` (or by closing the window)."""
        await self.switch_to_headed(url)
        self._user_window_open = True

    async def close_user_window(self, url: str = "") -> None:
        """Return the user-initiated native window to the in-panel headless view."""
        self._user_window_open = False
        await self.end_takeover(url)

    async def _os_focus(self) -> None:
        """Best-effort: raise the Chromium app to the foreground (macOS only)."""
        import sys
        if sys.platform != "darwin":
            return
        try:
            proc = await asyncio.create_subprocess_exec(
                "osascript", "-e", 'tell application "Chromium" to activate',
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            )
            await proc.wait()
        except Exception:
            pass

    async def navigate(self, url: str, *, max_chars: int = 8000) -> dict[str, Any]:
        if not await self._wait_for_control():
            return {
                "url": url,
                "status": 0,
                "title": "",
                "text": "",
                "error": _user_control_message(),
                "code": "BROWSER_USER_CONTROLLED",
            }
        async with self._action_lock:
            self._invalidate_snapshot()
            page = await self.page()
            response = await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            final_url = page.url
            # Guard against server-side redirects to blocked destinations.  The
            # browser already made the TCP connection, but we suppress the content
            # so the agent never reads internal service responses.
            try:
                _check_url(final_url)
            except SSRFBlockedError as exc:
                return {
                    "url": final_url,
                    "status": 0,
                    "title": "",
                    "text": "",
                    "error": str(exc),
                    "code": "NAVIGATION_URL_BLOCKED",
                }
            status = response.status if response else 0
            title = await page.title()
            html = await page.content()
            text = _html_to_text(html, max_chars=max_chars)
            try:
                evaluated_links = await page.evaluate(
                    f"([maxArg, textArg]) => ({_BROWSER_TEXT_LINKS_JS})(maxArg, textArg)",
                    [120, 200],
                )
                links = evaluated_links if isinstance(evaluated_links, list) else _html_links(html, final_url)
            except Exception:
                links = _html_links(html, final_url)
            await self._emit_frame("navigate", url=page.url, title=title)
            return {
                "url": page.url,
                "status": status,
                "title": title,
                "text": text,
                "links": links,
                "page_signal": _browser_page_signal(page.url, title, text),
                "error": None,
            }

    async def _append_frame_inspection(
        self,
        page: Any,
        frames: list[Any],
        elements: list[dict[str, Any]],
        refs: dict[str, dict[str, Any]],
        *,
        limit: int,
        text_limit: int,
    ) -> None:
        remaining = max(0, limit - len(elements))
        for frame in frames:
            if not remaining or frame is page.main_frame:
                continue
            offset = await self._frame_offset(frame, page)
            if offset is None:
                continue
            local = await frame.evaluate(
                f"([maxArg, textArg]) => ({_BROWSER_INSPECT_JS})(maxArg, textArg)",
                [remaining, text_limit],
            )
            local_elements = local.get("elements", []) if isinstance(local, dict) else []
            start = len(elements)
            if local_elements:
                await frame.evaluate(
                    """(startArg) => {
                        for (const node of document.querySelectorAll('[data-cyrene-ref]')) {
                            const oldValue = Number(node.getAttribute('data-cyrene-ref') || 0);
                            if (oldValue > 0) node.setAttribute('data-cyrene-ref', String(startArg + oldValue));
                        }
                    }""",
                    start,
                )
            for local_item in local_elements:
                item = self._transform_frame_info(local_item, offset)
                old_number = str(local_item.get("ref") or "").removeprefix("e").removeprefix("E")
                new_number = start + int(old_number or 0)
                item["ref"] = f"e{new_number}"
                if str(item.get("selector") or "").startswith('[data-cyrene-ref='):
                    item["selector"] = f'[data-cyrene-ref="{new_number}"]'
                item["context"] = {
                    "frameDepth": 1,
                    "frameUrl": str(frame.url or ""),
                    "shadowDepth": 0,
                }
                elements.append(item)
                refs[item["ref"].lower()] = {"frame": frame, "nested": True}
            remaining = max(0, limit - len(elements))
            if remaining:
                shadow = await frame.evaluate(
                    f"([maxArg, textArg, startArg]) => ({_BROWSER_SHADOW_INSPECT_JS})(maxArg, textArg, startArg)",
                    [remaining, text_limit, len(elements)],
                )
                for local_item in shadow.get("elements", []) if isinstance(shadow, dict) else []:
                    item = self._transform_frame_info(local_item, offset)
                    item["context"] = {
                        "frameDepth": 1,
                        "frameUrl": str(frame.url or ""),
                        "shadowDepth": int(local_item.get("shadowDepth") or 1),
                    }
                    elements.append(item)
                    refs[str(item.get("ref") or "").lower()] = {
                        "frame": frame,
                        "nested": True,
                    }
                remaining = max(0, limit - len(elements))

    async def inspect(self, *, max_elements: int = 80, text_limit: int = 160) -> dict[str, Any]:
        if not await self._wait_for_control():
            return {
                "ok": False,
                "url": self._safe_url(),
                "title": "",
                "error": _user_control_message(),
                "code": "BROWSER_USER_CONTROLLED",
                "elements": [],
            }
        async with self._action_lock:
            page = await self.page()
            frames = list(page.frames)
            clear_script = r"""() => {
                const roots = [document];
                for (let index = 0; index < roots.length; index += 1) {
                    const root = roots[index];
                    for (const node of Array.from(root.querySelectorAll ? root.querySelectorAll('*') : [])) {
                        node.removeAttribute('data-cyrene-ref');
                        if (node.shadowRoot && !roots.includes(node.shadowRoot)) roots.push(node.shadowRoot);
                    }
                }
            }"""
            await asyncio.gather(
                *(frame.evaluate(clear_script) for frame in frames),
                return_exceptions=True,
            )
            result = await page.evaluate(
                f"([maxArg, textArg]) => ({_BROWSER_INSPECT_JS})(maxArg, textArg)",
                [max_elements, text_limit],
            )
            if isinstance(result, dict):
                elements = result.get("elements") if isinstance(result.get("elements"), list) else []
                refs: dict[str, dict[str, Any]] = {
                    str(item.get("ref") or "").lower(): {
                        "frame": page.main_frame,
                        "nested": False,
                    }
                    for item in elements
                    if isinstance(item, dict) and item.get("ref")
                }
                limit = max(1, min(200, int(max_elements or 80)))
                remaining = max(0, limit - len(elements))

                if remaining:
                    shadow = await page.main_frame.evaluate(
                        f"([maxArg, textArg, startArg]) => ({_BROWSER_SHADOW_INSPECT_JS})(maxArg, textArg, startArg)",
                        [remaining, text_limit, len(elements)],
                    )
                    for item in shadow.get("elements", []) if isinstance(shadow, dict) else []:
                        item["context"] = {
                            "frameDepth": 0,
                            "frameUrl": str(page.url or ""),
                            "shadowDepth": int(item.get("shadowDepth") or 1),
                        }
                        elements.append(item)
                        refs[str(item.get("ref") or "").lower()] = {
                            "frame": page.main_frame,
                            "nested": True,
                        }
                    remaining = max(0, limit - len(elements))

                await self._append_frame_inspection(
                    page,
                    frames,
                    elements,
                    refs,
                    limit=limit,
                    text_limit=text_limit,
                )
                result["elements"] = elements
                snapshot_token = secrets.token_urlsafe(32)
                snapshot_url = str(result.get("url") or page.url)
                self._latest_snapshot = {
                    "token": snapshot_token,
                    "url": snapshot_url,
                    "issued_at": time.monotonic(),
                    "page": page,
                    "refs": refs,
                }
                result["snapshot_token"] = snapshot_token
                result["page_signal"] = _browser_page_signal(
                    str(result.get("url") or page.url),
                    str(result.get("title") or await page.title()),
                    str(result.get("text") or ""),
                )
                return result
            return {
                "ok": False,
                "url": page.url,
                "title": await page.title(),
                "error": _l("Unable to inspect the page.", "无法检查页面。"),
                "code": "BROWSER_INSPECT_FAILED",
                "elements": [],
            }

    async def navigation_guard(self, target_url: str, reason: str, snapshot_token: str = "") -> dict[str, Any]:
        page = self._page
        if page is None:
            if reason == "ui_unreachable":
                return {
                    "ok": False,
                    "allowed": False,
                    "code": "SNAPSHOT_CREDENTIAL_REQUIRED",
                    "error": _browser_error_for_code(
                        "SNAPSHOT_CREDENTIAL_REQUIRED", "", ""
                    ),
                }
            return {"ok": True, "allowed": True, "targetUrl": target_url}
        current_url = str(page.url or "")
        normalized = await page.evaluate(
            "([target, current]) => ({target: new URL(target, current).href, current: new URL(current).href})",
            [target_url, current_url],
        )
        normalized_target = str(normalized.get("target") or target_url) if isinstance(normalized, dict) else target_url
        normalized_current = str(normalized.get("current") or current_url) if isinstance(normalized, dict) else current_url
        if normalized_target == normalized_current:
            return {
                "ok": False,
                "allowed": False,
                "code": "ALREADY_AT_TARGET",
                "error": _browser_error_for_code("ALREADY_AT_TARGET", "", ""),
                "url": normalized_current,
                "tabId": "playwright",
            }
        if reason == "user_exact_url":
            return {"ok": True, "allowed": True, "targetUrl": normalized_target}
        if reason == "ui_unreachable":
            credential = self._latest_snapshot
            valid = bool(
                credential
                and snapshot_token
                and secrets.compare_digest(snapshot_token, str(credential.get("token") or ""))
                and credential.get("page") is page
                and str(credential.get("url") or "") == current_url
                and time.monotonic() - float(credential.get("issued_at") or 0) <= 120
            )
            if not valid:
                return {
                    "ok": False,
                    "allowed": False,
                    "code": "SNAPSHOT_CREDENTIAL_INVALID",
                    "error": _browser_error_for_code(
                        "SNAPSHOT_CREDENTIAL_INVALID", "", ""
                    ),
                }
            self._invalidate_snapshot()
            scan = await self.visible_link_matches(normalized_target)
            matches = scan.get("matches") if isinstance(scan.get("matches"), list) else []
            if matches:
                return {
                    "ok": False,
                    "allowed": False,
                    "code": "VISIBLE_LINK_AVAILABLE",
                    "error": _browser_error_for_code(
                        "VISIBLE_LINK_AVAILABLE", "", ""
                    ),
                    "targetUrl": normalized_target,
                    "matches": matches,
                }
        return {"ok": True, "allowed": True, "targetUrl": normalized_target}

    async def visible_link_matches(self, target_url: str) -> dict[str, Any]:
        """Return rendered anchors whose resolved href equals *target_url*."""
        if not await self._wait_for_control():
            return {
                "ok": False,
                "url": self._safe_url(),
                "error": _user_control_message(),
                "code": "BROWSER_USER_CONTROLLED",
                "matches": [],
            }
        async with self._action_lock:
            page = await self.page()
            result = await page.evaluate(
                r"""(target) => {
                    let normalizedTarget = '';
                    try { normalizedTarget = new URL(target, location.href).href; }
                    catch (_) { return {ok: false, code: 'INVALID_TARGET_URL', matches: []}; }
                    const clean = (value, limit = 200) => String(value || '').replace(/\s+/g, ' ').trim().slice(0, limit);
                    // data-cyrene-ref is a shared namespace with browser_snapshot's
                    // inspect script, which numbers from 1 independently. Allocate
                    // past the current max so the two schemes never collide.
                    let nextRef = 1;
                    for (const el of document.querySelectorAll('[data-cyrene-ref]')) {
                        const n = Number(el.getAttribute('data-cyrene-ref') || 0);
                        if (Number.isInteger(n) && n >= nextRef) nextRef = n + 1;
                    }
                    const matches = [];
                    for (const el of Array.from(document.querySelectorAll('a[href]'))) {
                        const style = window.getComputedStyle(el);
                        const rect = el.getBoundingClientRect();
                        if (!style || style.display === 'none' || style.visibility === 'hidden' || Number(style.opacity) === 0) continue;
                        if (!rect || rect.width <= 0 || rect.height <= 0) continue;
                        let href = '';
                        try { href = new URL(el.getAttribute('href') || '', location.href).href; } catch (_) { continue; }
                        if (href !== normalizedTarget) continue;
                        const imageAlt = Array.from(el.querySelectorAll('img[alt]')).map((img) => img.getAttribute('alt') || '').join(' ');
                        const text = clean(el.innerText || el.getAttribute('aria-label') || el.getAttribute('title') || imageAlt);
                        let refNumber = Number(el.getAttribute('data-cyrene-ref') || 0);
                        if (!Number.isInteger(refNumber) || refNumber < 1) {
                            refNumber = nextRef;
                            nextRef += 1;
                            el.setAttribute('data-cyrene-ref', String(refNumber));
                        }
                        matches.push({ref: 'e' + refNumber, text, url: href});
                    }
                    return {ok: true, url: location.href, targetUrl: normalizedTarget, matches};
                }""",
                target_url,
            )
            if isinstance(result, dict):
                return _sanitize_browser_result(
                    result,
                    "The target URL is invalid.",
                    "目标网址无效。",
                )
            return {
                "ok": False,
                "error": _l(
                    "The visible-link scan failed.",
                    "可见链接扫描失败。",
                ),
                "code": "VISIBLE_LINK_SCAN_FAILED",
                "matches": [],
            }

    async def _find_target(
        self,
        mode: str,
        value: str,
        *,
        exact: bool = False,
        frame_hint: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        page = await self.page()
        entry = frame_hint or (self._snapshot_ref_entry(value) if mode == "ref" else None)

        async def run(frame: Any, *, nested: bool) -> dict[str, Any]:
            if nested:
                result = await frame.evaluate(
                    f"([modeArg, valueArg, exactArg, includeLight]) => ({_BROWSER_NESTED_FIND_JS})(modeArg, valueArg, exactArg, true, includeLight)",
                    [mode, value, exact, frame is not page.main_frame],
                )
            else:
                result = await page.evaluate(
                    f"([modeArg, valueArg, exactArg]) => ({_BROWSER_FIND_JS})(modeArg, valueArg, exactArg, true)",
                    [mode, value, exact],
                )
            if not isinstance(result, dict) or result.get("ok") is not True:
                return result if isinstance(result, dict) else {"ok": False, "code": "TARGET_NOT_FOUND"}
            local_x = result.get("x")
            local_y = result.get("y")
            if frame is not page.main_frame:
                offset = await self._frame_offset(frame, page)
                if offset is None:
                    return {"ok": False, "code": "FRAME_DETACHED"}
                result = self._transform_frame_info(result, offset)
            result["_frame"] = frame
            result["_nested"] = nested
            result["_local_x"] = local_x
            result["_local_y"] = local_y
            return result

        if entry and entry.get("frame") is not None:
            return await run(entry["frame"], nested=bool(entry.get("nested")))

        legacy = await run(page.main_frame, nested=False)
        if legacy.get("ok") is True:
            return legacy
        shadow = await run(page.main_frame, nested=True)
        if shadow.get("ok") is True:
            return shadow
        for frame in page.frames:
            if frame is page.main_frame:
                continue
            nested = await run(frame, nested=True)
            if nested.get("ok") is True:
                return nested
        return legacy

    async def _semantic_content_state(self, page: Any) -> dict[str, str]:
        try:
            state = await page.evaluate(
                r"""() => {
                    const clean = (value) => String(value || '').replace(/\s+/g, ' ').trim();
                    const semantic = Array.from(document.querySelectorAll(
                        'h1,h2,[role="heading"],main,article,[role="dialog"]'
                    )).filter((el) => {
                        const r = el.getBoundingClientRect();
                        const s = getComputedStyle(el);
                        return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
                    }).map((el) => clean(el.innerText || el.textContent).slice(0, 500))
                      .filter(Boolean).slice(0, 12).join('\n').slice(0, 3000);
                    return {url: location.href, title: document.title, semantic};
                }"""
            )
            if isinstance(state, dict):
                return {key: str(state.get(key) or "") for key in ("url", "title", "semantic")}
        except Exception:
            pass
        return {"url": str(page.url or ""), "title": "", "semantic": ""}

    async def _settle_after_interaction(
        self, page: Any, *, before: dict[str, str] | None = None, timeout_ms: int = 3000
    ) -> None:
        """Wait for semantic content, title, or route changes after a click."""
        if before is not None:
            deadline = time.monotonic() + max(0, timeout_ms) / 1000
            while time.monotonic() < deadline:
                current = await self._semantic_content_state(page)
                if any(current.get(key) != before.get(key) for key in ("url", "title", "semantic")):
                    await asyncio.sleep(0.4)
                    return
                await asyncio.sleep(0.1)
            return
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=timeout_ms)
        except Exception:
            pass
        await asyncio.sleep(0.4)

    def _click_debounced(self, debounce_seconds: float = 0.8) -> bool:
        return time.monotonic() - self._last_agent_click_completed_at < debounce_seconds

    def _click_debounced_result(self, page: Any) -> dict[str, Any]:
        return {
            "ok": False,
            "url": str(page.url or ""),
            "title": "",
            "error": _browser_error_for_code("CLICK_DEBOUNCED", "", ""),
            "code": "CLICK_DEBOUNCED",
        }

    async def _interaction_observation(self, page: Any) -> dict[str, Any]:
        try:
            body_text = await page.locator("body").inner_text(timeout=1000)
        except Exception:
            body_text = ""
        title = await page.title()
        preview = _page_text_preview(body_text)
        return {
            "page_signal": _browser_page_signal(page.url, title, preview),
            "text": preview,
        }

    async def _adopt_popup_after_click(self, source_page: Any, pages_before: set[Any]) -> dict[str, Any] | None:
        if self._context is None:
            return None
        new_pages = [page for page in self._context.pages if page not in pages_before and not page.is_closed()]
        if not new_pages:
            return None
        popup = new_pages[-1]
        self._page = popup
        try:
            await popup.wait_for_load_state("domcontentloaded", timeout=3000)
        except Exception:
            pass
        title = await popup.title()
        observation = await self._interaction_observation(popup)
        return {
            "ok": True,
            "url": popup.url,
            "title": title,
            "tabId": "playwright",
            "active_tab_id": "playwright",
            "opened_new_tab": True,
            "source_tab_id": "playwright-source",
            "source_url": source_page.url,
            **observation,
        }

    async def _mouse_click_target(self, mode: str, value: str, *, exact: bool = False, target_label: str = "") -> dict[str, Any]:
        if not await self._wait_for_control():
            return {
                "ok": False,
                "url": self._safe_url(),
                "title": "",
                "error": _user_control_message(),
                "code": "BROWSER_USER_CONTROLLED",
            }
        async with self._action_lock:
            frame_hint = self._snapshot_ref_entry(value) if mode == "ref" else None
            self._invalidate_snapshot()
            page = await self.page()
            if self._click_debounced():
                return self._click_debounced_result(page)
            info = await self._find_target(mode, value, exact=exact, frame_hint=frame_hint)
            if not info.get("ok"):
                failure = _sanitize_browser_result(
                    info,
                    "The browser element is unavailable.",
                    "浏览器元素不可用。",
                )
                return {
                    "ok": False,
                    "url": page.url,
                    "title": await page.title(),
                    "error": failure["error"],
                    "code": str(failure.get("code") or "TARGET_UNAVAILABLE"),
                }
            before = await self._semantic_content_state(page)
            pages_before = set(self._context.pages) if self._context is not None else {page}
            try:
                await page.mouse.click(float(info.get("x") or 0), float(info.get("y") or 0))
                await self._settle_after_interaction(page, before=before)
            finally:
                self._last_agent_click_completed_at = time.monotonic()
            popup_result = await self._adopt_popup_after_click(page, pages_before)
            if popup_result is not None:
                popup_result["box"] = info.get("box")
                await self._emit_frame("click", target=target_label or value, box=info.get("box"), url=popup_result["url"], title=popup_result["title"])
                return popup_result
            title = await page.title()
            observation = await self._interaction_observation(page)
            await self._emit_frame("click", target=target_label or value, box=info.get("box"), url=page.url, title=title)
            return {"ok": True, "url": page.url, "title": title, "box": info.get("box"), **observation}

    async def click(self, selector: str) -> dict[str, Any]:
        if not await self._wait_for_control():
            return {
                "ok": False,
                "url": self._safe_url(),
                "title": "",
                "error": _user_control_message(),
                "code": "BROWSER_USER_CONTROLLED",
            }
        async with self._action_lock:
            self._invalidate_snapshot()
            from playwright.async_api import expect

            page = await self.page()
            if self._click_debounced():
                return self._click_debounced_result(page)
            el = page.locator(selector)
            try:
                await expect(el).to_be_visible(timeout=5000)
            except Exception:
                # The existing top-page locator remains authoritative; child
                # frames are a fallback only when it cannot produce a target.
                el = None
                for frame in page.frames:
                    if frame is page.main_frame:
                        continue
                    candidate = frame.locator(selector)
                    try:
                        await expect(candidate).to_be_visible(timeout=500)
                    except Exception:
                        continue
                    el = candidate
                    break
                if el is None:
                    raise
            box = await el.bounding_box()
            before = await self._semantic_content_state(page)
            pages_before = set(self._context.pages) if self._context is not None else {page}
            try:
                await el.click()
                await self._settle_after_interaction(page, before=before)
            finally:
                self._last_agent_click_completed_at = time.monotonic()
            popup_result = await self._adopt_popup_after_click(page, pages_before)
            if popup_result is not None:
                popup_result["box"] = box
                await self._emit_frame("click", target=selector, box=box, url=popup_result["url"], title=popup_result["title"])
                return popup_result
            title = await page.title()
            observation = await self._interaction_observation(page)
            await self._emit_frame("click", target=selector, box=box, url=page.url, title=title)
            return {"ok": True, "url": page.url, "title": title, **observation}

    async def click_ref(self, ref: str) -> dict[str, Any]:
        return await self._mouse_click_target("ref", ref, target_label=ref)

    async def click_text(self, text: str, *, exact: bool = False) -> dict[str, Any]:
        return await self._mouse_click_target("text", text, exact=exact, target_label=text)

    async def click_at(self, x: int, y: int) -> dict[str, Any]:
        if not await self._wait_for_control():
            return {
                "ok": False,
                "url": self._safe_url(),
                "title": "",
                "error": _user_control_message(),
                "code": "BROWSER_USER_CONTROLLED",
            }
        async with self._action_lock:
            self._invalidate_snapshot()
            page = await self.page()
            if self._click_debounced():
                return self._click_debounced_result(page)
            before = await self._semantic_content_state(page)
            try:
                await page.mouse.click(x, y)
                await self._settle_after_interaction(page, before=before)
            finally:
                self._last_agent_click_completed_at = time.monotonic()
            title = await page.title()
            observation = await self._interaction_observation(page)
            box = {"x": x, "y": y, "w": 1, "h": 1}
            await self._emit_frame("click", target=f"{x},{y}", box=box, url=page.url, title=title)
            return {"ok": True, "url": page.url, "title": title, "box": box, **observation}

    async def type_text(self, selector: str, text: str, *, submit: bool = False) -> dict[str, Any]:
        if not await self._wait_for_control():
            return {
                "ok": False,
                "url": self._safe_url(),
                "title": "",
                "error": _user_control_message(),
                "code": "BROWSER_USER_CONTROLLED",
            }
        async with self._action_lock:
            self._invalidate_snapshot()
            page = await self.page()
            el = page.locator(selector)
            if await el.count() == 0:
                for frame in page.frames:
                    if frame is page.main_frame:
                        continue
                    candidate = frame.locator(selector)
                    if await candidate.count() > 0:
                        el = candidate
                        break
            box = await el.bounding_box()
            await el.fill(text)
            if submit:
                await el.press("Enter")
                await page.wait_for_load_state()
            title = await page.title()
            await self._emit_frame("type", target=selector, box=box, url=page.url, title=title)
            return {"ok": True, "url": page.url, "title": title}

    async def type_ref(self, ref: str, text: str, *, submit: bool = False) -> dict[str, Any]:
        if not await self._wait_for_control():
            return {
                "ok": False,
                "url": self._safe_url(),
                "title": "",
                "error": _user_control_message(),
                "code": "BROWSER_USER_CONTROLLED",
            }
        async with self._action_lock:
            entry = self._snapshot_ref_entry(ref)
            self._invalidate_snapshot()
            page = await self.page()
            selector = f'[data-cyrene-ref="{str(ref).removeprefix("e").removeprefix("E")}"]'
            if entry and entry.get("nested") and entry.get("frame") is not None:
                el = entry["frame"].locator(selector)
            else:
                # Preserve the historical light-DOM refresh behavior.
                await page.evaluate(
                    f"([maxArg, textArg]) => ({_BROWSER_INSPECT_JS})(maxArg, textArg)",
                    [120, 160],
                )
                el = page.locator(selector)
            box = await el.bounding_box()
            await el.fill(text)
            if submit:
                await el.press("Enter")
                try:
                    await page.wait_for_load_state(timeout=5000)
                except Exception:
                    pass
            title = await page.title()
            await self._emit_frame("type", target=ref, box=box, url=page.url, title=title)
            return {"ok": True, "url": page.url, "title": title}

    async def _focus_ref_for_key(self, page: Any, ref: str) -> dict[str, Any] | None:
        normalized = str(ref or "").strip()
        if not normalized:
            return None
        entry = self._snapshot_ref_entry(normalized)
        selector = f'[data-cyrene-ref="{normalized.removeprefix("e").removeprefix("E")}"]'
        if entry and entry.get("nested") and entry.get("frame") is not None:
            el = entry["frame"].locator(selector)
        else:
            el = page.locator(selector)
        box = await el.bounding_box()
        if box is None:
            raise LookupError("Element not found")
        await el.focus()
        return box

    async def press_key(
        self,
        key: str,
        *,
        modifiers: list[str] | None = None,
        repeat: int = 1,
        hold_ms: int = 0,
        ref: str = "",
    ) -> dict[str, Any]:
        if not await self._wait_for_control():
            return {
                "ok": False,
                "url": self._safe_url(),
                "title": "",
                "error": _user_control_message(),
                "code": "BROWSER_USER_CONTROLLED",
            }
        parsed_mods, main_key, display = _normalize_playwright_key(
            key, modifiers, allow_chord=True
        )
        repeat_n = int(repeat)
        hold_n = int(hold_ms)
        if repeat_n < 1 or repeat_n > 50:
            raise ValueError("repeat must be between 1 and 50")
        if hold_n < 0 or hold_n > 5000:
            raise ValueError("hold_ms must be between 0 and 5000")
        async with self._action_lock:
            page = await self.page()
            try:
                box = await self._focus_ref_for_key(page, ref)
            except LookupError:
                return _browser_failure(
                    "TARGET_NOT_FOUND",
                    "The browser element was not found.",
                    "未找到浏览器元素。",
                    url=page.url,
                    title=await page.title(),
                )
            self._invalidate_snapshot()
            is_non_ascii = len(main_key) == 1 and ord(main_key) > 0x7E
            has_command_mod = any(mod in {"Control", "Alt", "Meta"} for mod in parsed_mods)
            for idx in range(repeat_n):
                if is_non_ascii and not has_command_mod:
                    await page.keyboard.insert_text(main_key)
                else:
                    pressed: list[str] = []
                    try:
                        for mod in parsed_mods:
                            if mod == main_key:
                                continue
                            await page.keyboard.down(mod)
                            pressed.append(mod)
                        await page.keyboard.down(main_key)
                        if hold_n > 0:
                            await page.wait_for_timeout(hold_n)
                        await page.keyboard.up(main_key)
                    finally:
                        for mod in reversed(pressed):
                            await page.keyboard.up(mod)
                if repeat_n > 1 and idx < repeat_n - 1:
                    await page.wait_for_timeout(15)
            if main_key == "Enter":
                try:
                    await page.wait_for_load_state(timeout=3000)
                except Exception:
                    pass
            title = await page.title()
            await self._emit_frame("key", target=display, box=box, url=page.url, title=title)
            return {
                "ok": True,
                "key": display,
                "repeat": repeat_n,
                "holdMs": hold_n,
                "url": page.url,
                "title": title,
                "box": box,
            }

    async def key_down(self, key: str, *, ref: str = "") -> dict[str, Any]:
        if not await self._wait_for_control():
            return {
                "ok": False,
                "url": self._safe_url(),
                "title": "",
                "error": _user_control_message(),
                "code": "BROWSER_USER_CONTROLLED",
            }
        _mods, main_key, display = _normalize_playwright_key(
            key, None, allow_chord=False
        )
        if len(main_key) == 1 and ord(main_key) > 0x7E:
            raise ValueError("Only physical/ASCII keys can be held down")
        async with self._action_lock:
            page = await self.page()
            try:
                box = await self._focus_ref_for_key(page, ref)
            except LookupError:
                return _browser_failure(
                    "TARGET_NOT_FOUND",
                    "The browser element was not found.",
                    "未找到浏览器元素。",
                    url=page.url,
                    title=await page.title(),
                )
            self._invalidate_snapshot()
            await page.keyboard.down(main_key)
            title = await page.title()
            await self._emit_frame("key", target=display, box=box, url=page.url, title=title)
            return {
                "ok": True,
                "key": display,
                "url": page.url,
                "title": title,
                "box": box,
            }

    async def key_up(self, key: str) -> dict[str, Any]:
        if not await self._wait_for_control():
            return {
                "ok": False,
                "url": self._safe_url(),
                "title": "",
                "error": _user_control_message(),
                "code": "BROWSER_USER_CONTROLLED",
            }
        _mods, main_key, display = _normalize_playwright_key(
            key, None, allow_chord=False
        )
        if len(main_key) == 1 and ord(main_key) > 0x7E:
            raise ValueError("Only physical/ASCII keys can be released")
        async with self._action_lock:
            self._invalidate_snapshot()
            page = await self.page()
            await page.keyboard.up(main_key)
            title = await page.title()
            await self._emit_frame("key", target=display, url=page.url, title=title)
            return {
                "ok": True,
                "key": display,
                "url": page.url,
                "title": title,
            }

    async def type_keys(
        self, text: str, *, delay_ms: int = 0, ref: str = ""
    ) -> dict[str, Any]:
        if not await self._wait_for_control():
            return {
                "ok": False,
                "url": self._safe_url(),
                "title": "",
                "error": _user_control_message(),
                "code": "BROWSER_USER_CONTROLLED",
            }
        if not isinstance(text, str) or not text:
            raise ValueError("text must be a non-empty string")
        if len(text) > 4000:
            raise ValueError("text length must not exceed 4000 characters")
        delay_n = int(delay_ms)
        if delay_n < 0 or delay_n > 200:
            raise ValueError("delay_ms must be between 0 and 200")
        if len(text) * delay_n > 30000:
            raise ValueError("Total key typing delay must not exceed 30000ms")
        async with self._action_lock:
            page = await self.page()
            try:
                box = await self._focus_ref_for_key(page, ref)
            except LookupError:
                return _browser_failure(
                    "TARGET_NOT_FOUND",
                    "The browser element was not found.",
                    "未找到浏览器元素。",
                    url=page.url,
                    title=await page.title(),
                )
            self._invalidate_snapshot()
            run: list[str] = []
            run_is_ascii: bool | None = None

            async def _flush() -> None:
                if not run:
                    return
                chunk = "".join(run)
                if run_is_ascii:
                    await page.keyboard.type(chunk, delay=delay_n)
                else:
                    if delay_n > 0:
                        for idx, ch in enumerate(chunk):
                            await page.keyboard.insert_text(ch)
                            if idx < len(chunk) - 1:
                                await page.wait_for_timeout(delay_n)
                    else:
                        await page.keyboard.insert_text(chunk)
                run.clear()

            i = 0
            while i < len(text):
                ch = text[i]
                if ch == "\r" and i + 1 < len(text) and text[i + 1] == "\n":
                    i += 1
                    continue
                is_ascii = (0x20 <= ord(ch) <= 0x7E) or ch in ("\n", "\r", "\t")
                if run_is_ascii is not None and is_ascii != run_is_ascii:
                    await _flush()
                run_is_ascii = is_ascii
                run.append(ch)
                i += 1
            await _flush()
            title = await page.title()
            await self._emit_frame("key", target=f"{len(text)} chars", box=box, url=page.url, title=title)
            return {
                "ok": True,
                "length": len(text),
                "url": page.url,
                "title": title,
                "box": box,
            }

    async def prepare_file_upload(self, ref: str) -> dict[str, Any]:
        """Resolve a Playwright file input without opening a native picker."""
        if not await self._wait_for_control():
            return {
                "ok": False,
                "url": self._safe_url(),
                "error": _user_control_message(),
                "code": "BROWSER_USER_CONTROLLED",
            }
        normalized = str(ref or "").strip().removeprefix("e").removeprefix("E")
        if not normalized.isdigit():
            return {
                "ok": False,
                "error": _l(
                    "The browser element ref is invalid.",
                    "浏览器元素 ref 无效。",
                ),
                "code": "INVALID_ELEMENT_REF",
            }
        async with self._action_lock:
            page = await self.page()
            entry = self._snapshot_ref_entry(f"e{normalized}")
            target_frame = entry.get("frame") if entry and entry.get("nested") else page.main_frame
            locator = target_frame.locator(f'[data-cyrene-ref="{normalized}"]')
            try:
                details = await locator.evaluate(
                    """el => ({
                        tag: String(el.tagName || '').toLowerCase(),
                        type: String(el.getAttribute('type') || '').toLowerCase(),
                        accept: String(el.getAttribute('accept') || ''),
                        multiple: el.hasAttribute('multiple'),
                        name: String(el.getAttribute('name') || ''),
                        ariaLabel: String(el.getAttribute('aria-label') || ''),
                        uploadId: (() => {
                            let value = String(el.getAttribute('data-cyrene-upload-id') || '');
                            if (!/^[a-zA-Z0-9_-]{16,100}$/.test(value)) {
                                const random = globalThis.crypto && typeof globalThis.crypto.randomUUID === 'function'
                                    ? globalThis.crypto.randomUUID()
                                    : Array.from(globalThis.crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, '0')).join('');
                                value = 'cyrene_' + random;
                                el.setAttribute('data-cyrene-upload-id', value);
                            }
                            return value;
                        })()
                    })"""
                )
            except Exception:
                logger.debug("Browser file input ref was not found", exc_info=True)
                return {
                    "ok": False,
                    "error": _browser_error_for_code("FILE_INPUT_NOT_FOUND", "", ""),
                    "code": "FILE_INPUT_NOT_FOUND",
                }
            if not isinstance(details, dict) or details.get("tag") != "input" or details.get("type") != "file":
                return {
                    "ok": False,
                    "error": _l(
                        "The browser ref is not a file input.",
                        "该浏览器 ref 不是文件输入框。",
                    ),
                    "code": "TARGET_NOT_FILE_INPUT",
                }
            top_url = str(page.url or "")
            upload_id = str(details.get("uploadId") or "")
            target_id = "upload_" + hashlib.sha256(f"{top_url}\n{upload_id}".encode("utf-8")).hexdigest()[:24]
            frame_url = str(target_frame.url or top_url)
            parsed = urlparse(frame_url)
            origin = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else ""
            return {
                "ok": True,
                "target": {
                    "id": target_id,
                    "ref": f"e{normalized}",
                    "uploadId": upload_id,
                    "tabId": "playwright",
                    "chooserId": "",
                    "mode": "selectMultiple" if details.get("multiple") else "selectSingle",
                    "multiple": bool(details.get("multiple")),
                    "accept": str(details.get("accept") or ""),
                    "name": str(details.get("name") or ""),
                    "ariaLabel": str(details.get("ariaLabel") or ""),
                    "topUrl": top_url,
                    "frameUrl": frame_url,
                    "origin": origin,
                },
            }

    async def set_input_files(self, target: dict[str, Any], file_paths: list[str]) -> dict[str, Any]:
        """Set an already-approved Playwright file input."""
        if not await self._wait_for_control():
            return {
                "ok": False,
                "url": self._safe_url(),
                "error": _user_control_message(),
                "code": "BROWSER_USER_CONTROLLED",
            }
        async with self._action_lock:
            page = await self.page()
            if str(page.url or "") != str(target.get("topUrl") or ""):
                return {
                    "ok": False,
                    "error": _browser_error_for_code("UPLOAD_PAGE_CHANGED", "", ""),
                    "code": "UPLOAD_PAGE_CHANGED",
                }
            upload_id = str(target.get("uploadId") or "")
            if not upload_id:
                return {
                    "ok": False,
                    "error": _browser_error_for_code("FILE_INPUT_EXPIRED", "", ""),
                    "code": "FILE_INPUT_EXPIRED",
                }
            locator = None
            locator_frame = None
            for frame in page.frames:
                candidate = frame.locator(f'[data-cyrene-upload-id="{upload_id}"]')
                try:
                    if await candidate.count() == 1:
                        locator = candidate
                        locator_frame = frame
                        break
                except Exception:
                    continue
            if locator is None:
                return {
                    "ok": False,
                    "error": _browser_error_for_code("FILE_INPUT_EXPIRED", "", ""),
                    "code": "FILE_INPUT_EXPIRED",
                }
            if str(locator_frame.url or "") != str(target.get("frameUrl") or target.get("topUrl") or ""):
                return {
                    "ok": False,
                    "error": _browser_error_for_code("UPLOAD_ORIGIN_CHANGED", "", ""),
                    "code": "UPLOAD_ORIGIN_CHANGED",
                }
            try:
                details = await locator.evaluate(
                    """el => ({
                        tag: String(el.tagName || '').toLowerCase(),
                        type: String(el.getAttribute('type') || '').toLowerCase(),
                        accept: String(el.getAttribute('accept') || ''),
                        multiple: el.hasAttribute('multiple'),
                        name: String(el.getAttribute('name') || ''),
                        ariaLabel: String(el.getAttribute('aria-label') || '')
                    })"""
                )
                if (
                    details.get("tag") != "input"
                    or details.get("type") != "file"
                    or str(details.get("accept") or "") != str(target.get("accept") or "")
                    or bool(details.get("multiple")) != bool(target.get("multiple"))
                    or str(details.get("name") or "") != str(target.get("name") or "")
                    or str(details.get("ariaLabel") or "") != str(target.get("ariaLabel") or "")
                ):
                    return {
                        "ok": False,
                        "error": _browser_error_for_code("UPLOAD_TARGET_CHANGED", "", ""),
                        "code": "UPLOAD_TARGET_CHANGED",
                    }
                await locator.set_input_files(file_paths)
            except Exception:
                logger.debug("Failed to set browser file input", exc_info=True)
                return {
                    "ok": False,
                    "error": _browser_error_for_code("SET_INPUT_FILES_FAILED", "", ""),
                    "code": "SET_INPUT_FILES_FAILED",
                }
            return {
                "ok": True,
                "target": dict(target),
                "files": [{"name": os.path.basename(item)} for item in file_paths],
                "url": str(page.url or ""),
                "title": await page.title(),
                "tabId": "playwright",
            }

    async def wait_for(self, *, selector: str = "", text: str = "", url_contains: str = "", timeout_ms: int = 5000) -> dict[str, Any]:
        if not await self._wait_for_control():
            return {
                "ok": False,
                "url": self._safe_url(),
                "title": "",
                "error": _user_control_message(),
                "code": "BROWSER_USER_CONTROLLED",
            }
        async with self._action_lock:
            page = await self.page()
            deadline = time.monotonic() + max(0.1, min(30.0, float(timeout_ms or 5000) / 1000.0))
            while time.monotonic() < deadline:
                url_ok = not url_contains or url_contains in page.url
                selector_ok = True
                text_ok = True
                if selector:
                    try:
                        selector_ok = await page.locator(selector).count() > 0
                    except Exception:
                        selector_ok = False
                if text:
                    try:
                        body_text = await page.locator("body").inner_text(timeout=500)
                    except Exception:
                        body_text = ""
                    text_ok = text in body_text
                if url_ok and selector_ok and text_ok:
                    return {"ok": True, "url": page.url, "title": await page.title()}
                if selector or text:
                    for frame in page.frames:
                        try:
                            include_light = frame is not page.main_frame
                            nested_ok = await frame.evaluate(
                                r"""([selector, text, includeLight]) => {
                                    const roots = [document];
                                    for (let index = 0; index < roots.length; index += 1) {
                                        for (const node of Array.from(roots[index].querySelectorAll ? roots[index].querySelectorAll('*') : [])) {
                                            if (node.shadowRoot && !roots.includes(node.shadowRoot)) roots.push(node.shadowRoot);
                                        }
                                    }
                                    const selected = includeLight ? roots : roots.slice(1);
                                    const selectorOk = !selector || selected.some((root) => root.querySelector && root.querySelector(selector));
                                    const textOk = !text || selected.some((root) => String(root.textContent || '').includes(text));
                                    return selectorOk && textOk;
                                }""",
                                [selector, text, include_light],
                            )
                        except Exception:
                            nested_ok = False
                        if nested_ok and url_ok:
                            return {"ok": True, "url": page.url, "title": await page.title()}
                await asyncio.sleep(0.15)
            return {
                "ok": False,
                "url": page.url,
                "title": await page.title(),
                "error": _l(
                    "Timed out waiting for the page condition.",
                    "等待页面条件时超时。",
                ),
                "code": "PAGE_WAIT_TIMEOUT",
            }

    async def network_log(self, *, max_entries: int = 40) -> dict[str, Any]:
        if not await self._wait_for_control():
            return {
                "ok": False,
                "url": self._safe_url(),
                "title": "",
                "error": _user_control_message(),
                "code": "BROWSER_USER_CONTROLLED",
                "entries": [],
            }
        async with self._action_lock:
            page = await self.page()
            result = await page.evaluate(
                """(maxArg) => {
                    const max = Math.max(1, Math.min(200, Number(maxArg) || 40));
                    const entries = performance.getEntriesByType('resource').slice(-max).map((e) => ({
                        name: String(e.name || ''),
                        type: String(e.initiatorType || ''),
                        durationMs: Math.round(Number(e.duration || 0)),
                        transferSize: Number(e.transferSize || 0),
                    }));
                    return { ok: true, url: location.href, title: document.title || '', entries };
                }""",
                max_entries,
            )
            if isinstance(result, dict):
                return result
            return _browser_failure(
                "BROWSER_NETWORK_LOG_FAILED",
                "The browser network log could not be read.",
                "无法读取浏览器网络日志。",
                url=page.url,
                title=await page.title(),
                entries=[],
            )

    async def screenshot_path(self, *, full_page: bool = True) -> str:
        page = await self.page()
        TEMP_DIR.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.NamedTemporaryFile(suffix=".png", dir=TEMP_DIR, delete=False)
        tmp.close()  # Playwright writes via path; release fd immediately
        try:
            await page.screenshot(path=tmp.name, full_page=full_page)
            validate_screenshot_file(tmp.name)
        except Exception:
            try:
                os.unlink(tmp.name)
            except OSError:
                pass
            raise
        return tmp.name

    async def _emit_frame(self, action: str, *, target: str | None = None, box: Any = None, url: str = "", title: str = "") -> None:
        """Publish a lightweight ``browser_frame`` SSE event with action metadata.

        Pixel frames stream over ``/ws/browser``. This SSE event intentionally
        avoids screenshots/base64 payloads so browser activity cannot clog the
        shared notification/chat SSE bus.
        """
        try:
            from cyrene.observability import debug

            page = self._page
            if page is None:
                return
            session_id, round_id = _active_plugin_run_identity()
            norm_box = None
            if isinstance(box, dict) and box:
                norm_box = {
                    "x": box.get("x", 0),
                    "y": box.get("y", 0),
                    "w": box.get("width", 0),
                    "h": box.get("height", 0),
                }
            await debug.publish_event({
                "type": "browser_frame",
                "session_id": session_id,
                "round_id": round_id,
                "url": url or page.url,
                "title": title,
                "action": action,
                "target": target,
                "box": norm_box,
                "ts": time.time(),
            })
        except Exception:
            logger.debug("browser_frame emit failed", exc_info=True)

    # -- Screencast (M2): continuous live frames over WebSocket --------------

    async def start_screencast(self, queue: "asyncio.Queue") -> None:
        """Register *queue* as a frame subscriber; start CDP screencast on demand."""
        async with self._screencast_lock:
            self._frame_subs.add(queue)
            # During a login takeover the live view is intentionally paused, and
            # the page is mid-restart — defer attaching until end_takeover.
            if not self._screencasting and not self._takeover_active:
                await self._attach_screencast()

    async def _attach_screencast(self) -> None:
        """(Re)attach a CDP screencast to the current page. Caller guards concurrency."""
        await self._ensure_started()
        self._cdp = await self._context.new_cdp_session(self._page)
        self._cdp.on("Page.screencastFrame", self._on_screencast_frame)
        vp = _viewport()
        await self._cdp.send("Page.startScreencast", {
            "format": "jpeg",
            "quality": _frame_quality(),
            "maxWidth": vp["width"],
            "maxHeight": vp["height"],
            "everyNthFrame": 1,
        })
        self._screencasting = True

    async def stop_screencast(self, queue: "asyncio.Queue") -> None:
        """Unregister *queue*; tear the CDP screencast down when the last one leaves."""
        async with self._screencast_lock:
            self._frame_subs.discard(queue)
            if self._frame_subs or not self._screencasting:
                return
            await self._teardown_screencast()

    async def _teardown_screencast(self) -> None:
        if self._cdp is not None:
            try:
                await self._cdp.send("Page.stopScreencast")
            except Exception:
                logger.debug("Failed to stop CDP screencast; frames may keep flowing", exc_info=True)
            try:
                await self._cdp.detach()
            except Exception:
                logger.debug("Failed to detach CDP session; live view may be orphaned", exc_info=True)
        self._cdp = None
        self._screencasting = False

    def _on_screencast_frame(self, params: dict[str, Any]) -> None:
        """CDP callback (sync): ack the frame and fan it out to subscriber queues.

        Slow consumers simply drop frames (bounded queues) rather than apply
        backpressure to the browser.
        """
        session_id = params.get("sessionId")
        if self._cdp is not None and session_id is not None:
            asyncio.create_task(self._safe_ack(session_id))
        available_queues = [
            queue for queue in list(self._frame_subs) if not queue.full()
        ]
        if not available_queues:
            return
        try:
            data = base64.b64decode(str(params.get("data") or ""), validate=False)
        except Exception:
            return
        frame = {
            "data": data,
            "url": self._page.url if self._page is not None else "",
            "content_type": "image/jpeg",
        }
        for queue in available_queues:
            try:
                queue.put_nowait(frame)
            except asyncio.QueueFull:
                pass

    async def _safe_ack(self, session_id: str) -> None:
        try:
            if self._cdp is not None:
                await self._cdp.send("Page.screencastFrameAck", {"sessionId": session_id})
        except Exception:
            logger.debug("CDP screencast ack failed; browser may stop pushing frames", exc_info=True)

    # -- User live-control (S3): mouse/keyboard injection over CDP -----------
    #
    # When the user "takes control" of the live view, the panel forwards input
    # here. CDP ``Input.*`` events drive the headless page directly, so the user
    # operates the same authenticated session the agent uses — no native window.
    # Sites that fingerprint headless still need ``open_user_window`` instead.

    def set_user_control(self, on: bool) -> None:
        self._user_control = bool(on)
        # Pause/resume agent browser actions: cleared blocks them, set lets them run.
        if self._user_control:
            self._control_released.clear()
        else:
            self._control_released.set()

    @property
    def user_control(self) -> bool:
        return self._user_control

    async def _wait_for_control(self, timeout: float = 600.0) -> bool:
        """Block while the user holds live control so an agent action doesn't fight
        them for the page. Returns True when clear to proceed, or False if the user
        still controls after *timeout* (the action should be skipped, not forced)."""
        if not self._user_control:
            return True
        try:
            await asyncio.wait_for(self._control_released.wait(), timeout=timeout)
        except asyncio.TimeoutError:
            pass
        return not self._user_control

    async def _ensure_input_cdp(self) -> Any:
        """Return a CDP session usable for Input.* events.

        Reuses the screencast session when present (the panel is normally
        streaming while the user controls); otherwise attaches a fresh one.
        """
        if self._cdp is not None:
            return self._cdp
        await self._ensure_started()
        self._cdp = await self._context.new_cdp_session(self._page)
        return self._cdp

    async def dispatch_mouse(
        self,
        *,
        type: str,
        x: float,
        y: float,
        button: str = "none",
        click_count: int = 0,
        delta_x: float = 0.0,
        delta_y: float = 0.0,
        modifiers: int = 0,
    ) -> None:
        """Inject a mouse event. ``x``/``y`` are viewport CSS pixels."""
        if not self._user_control:
            return
        cdp = await self._ensure_input_cdp()
        params: dict[str, Any] = {"type": type, "x": float(x), "y": float(y), "modifiers": int(modifiers)}
        if type in ("mousePressed", "mouseReleased"):
            params["button"] = button or "left"
            params["clickCount"] = click_count or 1
        elif type == "mouseMoved":
            params["button"] = button or "none"
        elif type == "mouseWheel":
            params["button"] = "none"
            params["deltaX"] = float(delta_x)
            params["deltaY"] = float(delta_y)
        await cdp.send("Input.dispatchMouseEvent", params)

    async def dispatch_key(
        self,
        *,
        type: str,
        key: str = "",
        code: str = "",
        text: str = "",
        key_code: int = 0,
        modifiers: int = 0,
    ) -> None:
        """Inject a keyboard event (``type`` is keyDown/keyUp/char)."""
        if not self._user_control:
            return
        cdp = await self._ensure_input_cdp()
        params: dict[str, Any] = {"type": type, "modifiers": int(modifiers)}
        if key:
            params["key"] = key
        if code:
            params["code"] = code
        if key_code:
            params["windowsVirtualKeyCode"] = int(key_code)
            params["nativeVirtualKeyCode"] = int(key_code)
        if text and type in ("keyDown", "char"):
            params["text"] = text
        await cdp.send("Input.dispatchKeyEvent", params)

    async def insert_text(self, text: str) -> None:
        """Insert a finished string (IME composition result / paste) at the caret.

        ``Input.insertText`` commits text directly, which is how CJK/IME input is
        delivered — the per-keystroke ``dispatch_key`` path only carries the Latin
        composition keys, not the composed characters.
        """
        if not self._user_control or not text:
            return
        cdp = await self._ensure_input_cdp()
        await cdp.send("Input.insertText", {"text": text})

    async def close(self) -> None:
        try:
            await self._teardown_screencast()
        except Exception:
            pass
        self._frame_subs.clear()
        try:
            if self._context is not None:
                await self._context.close()
        except Exception:
            pass
        try:
            if self._pw is not None:
                await self._pw.stop()
        except Exception:
            pass
        self._context = None
        self._page = None
        self._pw = None
        self._user_control = False
        self._user_window_open = False
        self._control_released.set()


# Returned to the agent when it tries a browser action while the user is driving.
def _user_control_message() -> str:
    return localized(
        "The user is controlling the browser, so Agent browser actions are paused. Wait for the user to return control instead of retrying.",
        "用户正在手动操作浏览器（已接管控制权），Agent 的浏览器操作已暂停。请等待用户交还控制权后再继续，不要反复重试。",
    )


_session: _BrowserSession | None = None


def _get_session() -> _BrowserSession:
    global _session
    if _session is None:
        _session = _BrowserSession()
    return _session


async def get_session() -> _BrowserSession:
    """Return the started, ready-to-use shared browser session."""
    session = _get_session()
    await session._ensure_started()
    return session


async def close_session() -> None:
    """Shut the shared browser session down (call on app shutdown)."""
    global _session
    if _session is not None:
        await _session.close()
        _session = None


# ---------------------------------------------------------------------------
# Public API (stable signatures consumed by tools.py)
# ---------------------------------------------------------------------------


async def open_local_file(path: str, workspace: str) -> dict[str, Any]:
    """Use a dedicated RPC rather than relaxing public URL validation."""
    if not electron_browser_available():
        return _browser_failure(
            "LOCAL_PREVIEW_UNAVAILABLE",
            "Local HTML preview requires the Electron desktop app.",
            "本地 HTML 预览需要 Electron 桌面应用。",
        )
    try:
        result = _sanitize_browser_result(
            await _electron_browser_rpc("openLocalFile", {"path": path, "workspace": workspace}),
            "The local HTML preview could not be opened.",
            "无法打开本地 HTML 预览。",
        )
        if result.get("ok") is not False:
            await _emit_electron_frame("navigate", result)
        return result
    except Exception as exc:
        logger.warning("Local HTML preview failed: %s", exc)
        return _electron_browser_failure(exc)


async def navigate(
    url: str,
    *,
    extract_text: bool = True,
    max_chars: int = 8000,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Open *url* in the shared browser session and return structured page data.

    Electron desktop calls are strict: an RPC failure is returned to the caller
    instead of silently opening a separate Playwright browser/profile. Outside
    Electron, Playwright and then plain ``httpx`` remain available as fallbacks.

    Returns::
        {"url": str, "status": int, "title": str, "text": str, "error": str | None}
    """
    url = _normalize_http_url(url)
    try:
        _check_url(url)
    except SSRFBlockedError as exc:
        return {
            "url": url,
            "status": 0,
            "title": "",
            "text": "",
            "error": str(exc),
            "code": "NAVIGATION_URL_BLOCKED",
        }
    if electron_browser_available():
        try:
            result = _sanitize_browser_result(
                await _electron_browser_rpc(
                    "navigate",
                    {"url": url, "maxChars": max_chars, "extractText": extract_text},
                ),
                "Electron desktop browser navigation failed.",
                "Electron 桌面浏览器导航失败。",
            )
            if result.get("ok") is False:
                failure = {
                    "url": str(result.get("url") or url),
                    "status": int(result.get("status") or 0),
                    "title": str(result.get("title") or ""),
                    "text": str(result.get("text") or ""),
                    "links": result.get("links") if isinstance(result.get("links"), list) else [],
                    "error": str(result["error"]),
                }
                if result.get("code"):
                    failure["code"] = str(result["code"])
                return failure
            await _emit_electron_frame("navigate", result)
            ret = {
                "url": str(result.get("url") or url),
                "status": int(result.get("status") or 0),
                "title": str(result.get("title") or ""),
                "text": str(result.get("text") or ""),
                "links": result.get("links") if isinstance(result.get("links"), list) else [],
                "error": None,
            }
            if isinstance(result.get("page_signal"), dict):
                ret["page_signal"] = result["page_signal"]
            tid = result.get("tabId")
            if tid:
                ret["tabId"] = str(tid)
            return ret
        except Exception as exc:
            logger.warning("Electron browser navigate failed (%s)", exc)
            failure = _electron_browser_failure(exc)
            return {
                "url": url,
                "status": 0,
                "title": "",
                "text": "",
                "links": [],
                "error": failure["error"],
                "code": failure["code"],
            }
    if _ensure_playwright() is not None:
        try:
            session = await get_session()
            return await session.navigate(url, max_chars=max_chars)
        except Exception as exc:
            logger.warning("Playwright navigate failed (%s); falling back to httpx", exc)
    result = await _httpx_navigate(url, extract_text=extract_text, max_chars=max_chars, headers=headers)
    if electron_browser_available():
        await _emit_electron_frame("navigate", result)
    return result


async def _httpx_navigate(
    url: str,
    *,
    extract_text: bool = True,
    max_chars: int = 8000,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    result: dict[str, Any] = {"url": url, "status": 0, "title": "", "text": "", "error": None}
    try:
        req_headers = {
            "User-Agent": _browser_user_agent(),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": _browser_accept_language(),
        }
        if headers:
            req_headers.update(headers)
        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=30.0,
            event_hooks={"response": [_ssrf_redirect_hook]},
        ) as client:
            response = await client.get(url, headers=req_headers)
            result["status"] = response.status_code
            result["url"] = str(response.url)
            response.raise_for_status()
            html = response.text

            title_match = re.search(r"<title[^>]*>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
            if title_match:
                result["title"] = re.sub(r"\s+", " ", title_match.group(1)).strip()

            if extract_text:
                result["text"] = _html_to_text(html, max_chars=max_chars)
            result["links"] = _html_links(html, str(response.url))
            result["page_signal"] = _browser_page_signal(
                str(response.url), str(result.get("title") or ""), str(result.get("text") or "")
            )
    except SSRFBlockedError as exc:
        result["error"] = str(exc)
        result["code"] = "NAVIGATION_URL_BLOCKED"
    except httpx.TimeoutException:
        result["error"] = _l(
            "The browser request timed out.",
            "浏览器请求超时。",
        )
        result["code"] = "BROWSER_REQUEST_TIMEOUT"
    except httpx.HTTPError as exc:
        logger.debug("Browser HTTP request failed for %s: %s", url, exc)
        result["error"] = _l(
            "The browser HTTP request failed.",
            "浏览器 HTTP 请求失败。",
        )
        result["code"] = "BROWSER_HTTP_ERROR"
    except Exception:
        logger.exception("browser_navigate failed for %s", url)
        result["error"] = _l(
            "The browser could not fetch the page.",
            "浏览器无法获取该页面。",
        )
        result["code"] = "BROWSER_FETCH_FAILED"
    return result


async def screenshot(
    url: str = "",
    *,
    full_page: bool = True,
    session_id: str | None = None,
    read_only: bool = False,
) -> dict[str, Any]:
    """Screenshot *url* or the current shared browser page.

    Returns ``{"ok": True, "path": "/tmp/…png"}`` or ``{"ok": False, "error": "..."}``.
    """
    url = str(url or "").strip()
    if read_only and url:
        return _browser_failure(
            "READ_ONLY_NAVIGATION_BLOCKED",
            "Read-only browser screenshots cannot navigate.",
            "只读浏览器截图不能执行导航。",
        )
    if url:
        url = _normalize_http_url(url)
        try:
            _check_url(url)
        except SSRFBlockedError as exc:
            return {
                "ok": False,
                "error": str(exc),
                "code": "NAVIGATION_URL_BLOCKED",
            }
    if electron_browser_available():
        try:
            nav = {"ok": True, "title": ""}
            if url:
                nav = await _electron_browser_rpc(
                    "navigate",
                    {"url": url, "maxChars": 0},
                    session_id=session_id,
                )
            if nav.get("ok") is not True:
                return _sanitize_browser_result(
                    {**nav, "ok": False},
                    "Electron desktop browser navigation failed.",
                    "Electron 桌面浏览器导航失败。",
                )
            result = await _electron_browser_rpc(
                "screenshot",
                {},
                session_id=session_id,
                round_id="" if read_only else None,
            )
            if result.get("ok") is not True:
                logger.warning("Electron screenshot rejected: code=%s error=%s", result.get("code"), result.get("error"))
                return _sanitize_browser_result(
                    {**result, "ok": False},
                    "Electron desktop browser screenshot failed.",
                    "Electron 桌面浏览器截图失败。",
                )
            TEMP_DIR.mkdir(parents=True, exist_ok=True)
            tmp = tempfile.NamedTemporaryFile(suffix=".png", dir=TEMP_DIR, delete=False)
            tmp.close()
            try:
                data = base64.b64decode(str(result.get("pngBase64") or ""), validate=True)
                with open(tmp.name, "wb") as fh:
                    fh.write(data)
                validate_screenshot_file(tmp.name)
            except Exception as exc:
                try:
                    os.unlink(tmp.name)
                except OSError:
                    pass
                raise ValueError(f"Browser screenshot validation failed: {exc}") from exc
            await _emit_electron_frame("screenshot", result)
            return {"ok": True, "path": tmp.name, "title": str(result.get("title") or nav.get("title") or "")}
        except Exception as exc:
            logger.warning("Electron screenshot failed (%s)", exc)
            return _browser_failure(
                "BROWSER_SCREENSHOT_FAILED",
                "The browser screenshot failed.",
                "浏览器截图失败。",
            )
    if _ensure_playwright() is None:
        return {
            "ok": False,
            "error": browser_runtime_unavailable_message(),
            "code": "BROWSER_RUNTIME_UNAVAILABLE",
        }
    try:
        session = await get_session()
        if url:
            navigation = await session.navigate(url)
            if navigation.get("error"):
                return {
                    "ok": False,
                    "error": str(navigation["error"]),
                    **(
                        {"code": str(navigation["code"])}
                        if navigation.get("code")
                        else {}
                    ),
                }
        elif session._page is None:
            return _browser_failure(
                "NO_BROWSER_PAGE",
                "No page is open. Call browser_navigate first.",
                "当前没有打开的页面。请先调用 browser_navigate。",
            )
        path = await session.screenshot_path(full_page=full_page)
        validate_screenshot_file(path)
        title = await (await session.page()).title()
        return {"ok": True, "path": path, "title": title}
    except Exception:
        logger.exception("screenshot failed for %s", url)
        return _browser_failure(
            "BROWSER_SCREENSHOT_FAILED",
            "The browser screenshot failed.",
            "浏览器截图失败。",
        )


async def inspect_page(
    *,
    max_elements: int = 80,
    text_limit: int = 160,
    session_id: str | None = None,
    read_only: bool = False,
) -> dict[str, Any]:
    """Return a structured snapshot of visible, actionable elements on the current page."""
    if electron_browser_available():
        try:
            result = _sanitize_browser_result(
                await _electron_browser_rpc(
                    "inspect",
                    {"maxElements": max_elements, "textLimit": text_limit},
                    session_id=session_id,
                    round_id="" if read_only else None,
                ),
                "Unable to inspect the page.",
                "无法检查页面。",
            )
            if result.get("ok") is True:
                result.setdefault(
                    "page_signal",
                    _browser_page_signal(
                        str(result.get("url") or ""),
                        str(result.get("title") or ""),
                        str(result.get("text") or ""),
                    ),
                )
                await _emit_electron_frame("inspect", result)
            return result
        except Exception as exc:
            logger.warning("Electron inspect failed (%s)", exc)
            return _electron_browser_failure(exc, elements=[])
    if _ensure_playwright() is None:
        return {
            "ok": False,
            "error": browser_runtime_unavailable_message(),
            "code": "BROWSER_RUNTIME_UNAVAILABLE",
            "elements": [],
        }
    session = _get_session()
    if session._page is None:
        return _browser_failure(
            "NO_BROWSER_PAGE",
            "No page is open. Call browser_navigate first.",
            "当前没有打开的页面。请先调用 browser_navigate。",
            elements=[],
        )
    try:
        return await session.inspect(max_elements=max_elements, text_limit=text_limit)
    except Exception as exc:
        logger.warning("Playwright inspect failed: %s", exc)
        return _browser_failure(
            "BROWSER_INSPECT_FAILED",
            "Unable to inspect the page.",
            "无法检查页面。",
            elements=[],
        )


async def visible_link_matches(target_url: str) -> dict[str, Any]:
    """Scan the current page for rendered anchors resolving to *target_url*."""
    target_url = _normalize_http_url(target_url)
    try:
        _check_url(target_url)
    except SSRFBlockedError as exc:
        return {
            "ok": False,
            "error": str(exc),
            "code": "NAVIGATION_URL_BLOCKED",
            "matches": [],
        }
    if electron_browser_available():
        try:
            result = await _electron_browser_rpc("visibleLinkMatches", {"url": target_url}, timeout=10.0)
            if not isinstance(result.get("matches"), list):
                result["matches"] = []
            return _sanitize_browser_result(
                result,
                "The visible-link scan failed.",
                "可见链接扫描失败。",
            )
        except Exception as exc:
            return _electron_browser_failure(exc, matches=[])
    if _ensure_playwright() is None:
        return {
            "ok": False,
            "error": browser_runtime_unavailable_message(),
            "code": "BROWSER_RUNTIME_UNAVAILABLE",
            "matches": [],
        }
    session = _get_session()
    if session._page is None:
        return _browser_failure(
            "NO_BROWSER_PAGE",
            "No page is open. Call browser_navigate first.",
            "当前没有打开的页面。请先调用 browser_navigate。",
            matches=[],
        )
    try:
        return await session.visible_link_matches(target_url)
    except Exception as exc:
        logger.warning("Playwright visible-link scan failed: %s", exc)
        return _browser_failure(
            "VISIBLE_LINK_SCAN_FAILED",
            "The visible-link scan failed.",
            "可见链接扫描失败。",
            matches=[],
        )


async def navigation_guard(target_url: str, reason: str, snapshot_token: str = "") -> dict[str, Any]:
    """Authorize direct navigation against current browser state and snapshot evidence."""
    target_url = _normalize_http_url(target_url)
    try:
        _check_url(target_url)
    except SSRFBlockedError as exc:
        return {"ok": False, "allowed": False, "code": "NAVIGATION_URL_BLOCKED", "error": str(exc)}
    if electron_browser_available():
        try:
            return _sanitize_browser_result(
                await _electron_browser_rpc(
                    "navigationGuard",
                    {"url": target_url, "reason": reason, "snapshotToken": snapshot_token},
                    timeout=10.0,
                ),
                "The browser navigation guard rejected the request.",
                "浏览器导航保护功能拒绝了该请求。",
            )
        except Exception as exc:
            return {
                "ok": False,
                "allowed": False,
                "code": "NAVIGATION_GUARD_UNAVAILABLE",
                "error": browser_runtime_unavailable_message(exc),
            }
    if _ensure_playwright() is None:
        if reason == "ui_unreachable":
            return {
                "ok": False,
                "allowed": False,
                "code": "SNAPSHOT_CREDENTIAL_UNAVAILABLE",
                "error": _browser_error_for_code(
                    "SNAPSHOT_CREDENTIAL_UNAVAILABLE", "", ""
                ),
            }
        return {"ok": True, "allowed": True, "targetUrl": target_url}
    session = _get_session()
    try:
        return await session.navigation_guard(target_url, reason, snapshot_token)
    except Exception as exc:
        logger.warning("Playwright navigation guard failed: %s", exc)
        return {
            "ok": False,
            "allowed": False,
            "code": "NAVIGATION_GUARD_UNAVAILABLE",
            "error": _browser_error_for_code(
                "NAVIGATION_GUARD_UNAVAILABLE", "", ""
            ),
        }


async def click(selector: str) -> dict[str, Any]:
    """Click an element on the current page by CSS selector."""
    if electron_browser_available():
        try:
            result = _sanitize_browser_result(
                await _electron_browser_rpc("click", {"selector": selector}),
                "The browser element could not be clicked.",
                "无法点击浏览器元素。",
            )
            if result.get("ok") is True:
                await _emit_electron_frame("click", result, target=selector, box=result.get("box"))
                return result
            logger.warning("Electron click ok:false (%s)", result.get("error"))
            return result
        except Exception as exc:
            logger.warning("Electron click failed (%s)", exc)
            return _electron_browser_failure(exc)
    if _ensure_playwright() is None:
        return {
            "ok": False,
            "error": browser_runtime_unavailable_message(),
            "code": "BROWSER_RUNTIME_UNAVAILABLE",
        }
    session = _get_session()
    if session._page is None:
        return _browser_failure(
            "NO_BROWSER_PAGE",
            "No page is open. Call browser_navigate first.",
            "当前没有打开的页面。请先调用 browser_navigate。",
        )
    try:
        return await session.click(selector)
    except Exception as exc:
        logger.warning("Playwright click failed: %s", exc)
        return _browser_failure(
            "BROWSER_CLICK_FAILED",
            "The browser element could not be clicked.",
            "无法点击浏览器元素。",
        )


async def click_ref(ref: str) -> dict[str, Any]:
    """Click an element from browser_snapshot by its stable ref (e.g. e12)."""
    if electron_browser_available():
        try:
            result = _sanitize_browser_result(
                await _electron_browser_rpc("clickRef", {"ref": ref}),
                "The browser element could not be clicked.",
                "无法点击浏览器元素。",
            )
            if result.get("ok") is True:
                await _emit_electron_frame("click", result, target=ref, box=result.get("box"))
            return result
        except Exception as exc:
            logger.warning("Electron click_ref failed (%s)", exc)
            return _electron_browser_failure(exc)
    if _ensure_playwright() is None:
        return {
            "ok": False,
            "error": browser_runtime_unavailable_message(),
            "code": "BROWSER_RUNTIME_UNAVAILABLE",
        }
    session = _get_session()
    if session._page is None:
        return _browser_failure(
            "NO_BROWSER_PAGE",
            "No page is open. Call browser_navigate first.",
            "当前没有打开的页面。请先调用 browser_navigate。",
        )
    try:
        return await session.click_ref(ref)
    except Exception as exc:
        logger.warning("Playwright click_ref failed: %s", exc)
        return _browser_failure(
            "BROWSER_CLICK_FAILED",
            "The browser element could not be clicked.",
            "无法点击浏览器元素。",
        )


async def click_text(text: str, *, exact: bool = False) -> dict[str, Any]:
    """Click a visible element whose accessible/text content matches *text*."""
    if electron_browser_available():
        try:
            result = _sanitize_browser_result(
                await _electron_browser_rpc("clickText", {"text": text, "exact": exact}),
                "The browser element could not be clicked.",
                "无法点击浏览器元素。",
            )
            if result.get("ok") is True:
                await _emit_electron_frame("click", result, target=text, box=result.get("box"))
            return result
        except Exception as exc:
            logger.warning("Electron click_text failed (%s)", exc)
            return _electron_browser_failure(exc)
    if _ensure_playwright() is None:
        return {
            "ok": False,
            "error": browser_runtime_unavailable_message(),
            "code": "BROWSER_RUNTIME_UNAVAILABLE",
        }
    session = _get_session()
    if session._page is None:
        return _browser_failure(
            "NO_BROWSER_PAGE",
            "No page is open. Call browser_navigate first.",
            "当前没有打开的页面。请先调用 browser_navigate。",
        )
    try:
        return await session.click_text(text, exact=exact)
    except Exception as exc:
        logger.warning("Playwright click_text failed: %s", exc)
        return _browser_failure(
            "BROWSER_CLICK_FAILED",
            "The browser element could not be clicked.",
            "无法点击浏览器元素。",
        )


async def click_at(x: int, y: int) -> dict[str, Any]:
    """Click the current page at viewport coordinates."""
    if electron_browser_available():
        try:
            result = _sanitize_browser_result(
                await _electron_browser_rpc("clickAt", {"x": x, "y": y}),
                "The browser page could not be clicked at those coordinates.",
                "无法在这些坐标点击浏览器页面。",
            )
            if result.get("ok") is True:
                await _emit_electron_frame("click", result, target=f"{x},{y}", box=result.get("box"))
            return result
        except Exception as exc:
            logger.warning("Electron click_at failed (%s)", exc)
            return _electron_browser_failure(exc)
    if _ensure_playwright() is None:
        return {
            "ok": False,
            "error": browser_runtime_unavailable_message(),
            "code": "BROWSER_RUNTIME_UNAVAILABLE",
        }
    session = _get_session()
    if session._page is None:
        return _browser_failure(
            "NO_BROWSER_PAGE",
            "No page is open. Call browser_navigate first.",
            "当前没有打开的页面。请先调用 browser_navigate。",
        )
    try:
        return await session.click_at(int(x), int(y))
    except Exception as exc:
        logger.warning("Playwright click_at failed: %s", exc)
        return _browser_failure(
            "BROWSER_CLICK_FAILED",
            "The browser page could not be clicked at those coordinates.",
            "无法在这些坐标点击浏览器页面。",
        )


async def type_text(selector: str, text: str, *, submit: bool = False) -> dict[str, Any]:
    """Type *text* into an element and optionally submit."""
    if electron_browser_available():
        try:
            result = _sanitize_browser_result(
                await _electron_browser_rpc(
                    "type", {"selector": selector, "text": text, "submit": submit}
                ),
                "The browser could not enter text in that element.",
                "浏览器无法在该元素中输入文本。",
            )
            if result.get("ok") is True:
                await _emit_electron_frame("type", result, target=selector)
                return result
            logger.warning("Electron type_text ok:false (%s)", result.get("error"))
            return result
        except Exception as exc:
            logger.warning("Electron type_text failed (%s)", exc)
            return _electron_browser_failure(exc)
    if _ensure_playwright() is None:
        return {
            "ok": False,
            "error": browser_runtime_unavailable_message(),
            "code": "BROWSER_RUNTIME_UNAVAILABLE",
        }
    session = _get_session()
    if session._page is None:
        return _browser_failure(
            "NO_BROWSER_PAGE",
            "No page is open. Call browser_navigate first.",
            "当前没有打开的页面。请先调用 browser_navigate。",
        )
    try:
        return await session.type_text(selector, text, submit=submit)
    except Exception as exc:
        logger.warning("Playwright type_text failed: %s", exc)
        return _browser_failure(
            "BROWSER_TYPE_FAILED",
            "The browser could not enter text in that element.",
            "浏览器无法在该元素中输入文本。",
        )


async def type_ref(ref: str, text: str, *, submit: bool = False) -> dict[str, Any]:
    """Type into an editable element from browser_snapshot by ref."""
    if electron_browser_available():
        try:
            result = _sanitize_browser_result(
                await _electron_browser_rpc(
                    "typeRef", {"ref": ref, "text": text, "submit": submit}
                ),
                "The browser could not enter text in that element.",
                "浏览器无法在该元素中输入文本。",
            )
            if result.get("ok") is True:
                await _emit_electron_frame("type", result, target=ref, box=result.get("box"))
            return result
        except Exception as exc:
            logger.warning("Electron type_ref failed (%s)", exc)
            return _electron_browser_failure(exc)
    if _ensure_playwright() is None:
        return {
            "ok": False,
            "error": browser_runtime_unavailable_message(),
            "code": "BROWSER_RUNTIME_UNAVAILABLE",
        }
    session = _get_session()
    if session._page is None:
        return _browser_failure(
            "NO_BROWSER_PAGE",
            "No page is open. Call browser_navigate first.",
            "当前没有打开的页面。请先调用 browser_navigate。",
        )
    try:
        return await session.type_ref(ref, text, submit=submit)
    except Exception as exc:
        logger.warning("Playwright type_ref failed: %s", exc)
        return _browser_failure(
            "BROWSER_TYPE_FAILED",
            "The browser could not enter text in that element.",
            "浏览器无法在该元素中输入文本。",
        )


_PW_MODIFIER_ORDER = ("Control", "Alt", "Shift", "Meta")
_PW_MODIFIER_ALIASES: dict[str, str] = {
    "shift": "Shift",
    "shiftleft": "Shift",
    "shiftright": "Shift",
    "control": "Control",
    "ctrl": "Control",
    "controlleft": "Control",
    "controlright": "Control",
    "alt": "Alt",
    "option": "Alt",
    "opt": "Alt",
    "altleft": "Alt",
    "altright": "Alt",
    "meta": "Meta",
    "command": "Meta",
    "cmd": "Meta",
    "super": "Meta",
    "metaleft": "Meta",
    "metaright": "Meta",
}
_PW_NAMED_KEYS: dict[str, str] = {
    "enter": "Enter",
    "return": "Enter",
    "escape": "Escape",
    "esc": "Escape",
    "tab": "Tab",
    "backspace": "Backspace",
    "delete": "Delete",
    "del": "Delete",
    "insert": "Insert",
    "ins": "Insert",
    "space": "Space",
    "spacebar": "Space",
    "arrowup": "ArrowUp",
    "up": "ArrowUp",
    "arrowdown": "ArrowDown",
    "down": "ArrowDown",
    "arrowleft": "ArrowLeft",
    "left": "ArrowLeft",
    "arrowright": "ArrowRight",
    "right": "ArrowRight",
    "home": "Home",
    "end": "End",
    "pageup": "PageUp",
    "pgup": "PageUp",
    "pagedown": "PageDown",
    "pgdown": "PageDown",
    "plus": "+",
    "minus": "-",
}
_PW_FUNCTION_KEY_RE = re.compile(r"^f([1-9]|1[0-9]|2[0-4])$", re.IGNORECASE)


def _normalize_pw_modifier(name: str) -> str | None:
    if not isinstance(name, str):
        return None
    key = name.strip().lower()
    if not key:
        return None
    if key in {"controlormeta", "cmdorctrl"}:
        return "Meta" if platform.system() == "Darwin" else "Control"
    return _PW_MODIFIER_ALIASES.get(key)


def _normalize_playwright_key(
    raw_key: str,
    modifiers: list[str] | None = None,
    *,
    allow_chord: bool = True,
) -> tuple[list[str], str, str]:
    """Parse and normalize a key or chord for Playwright keyboard calls."""
    if not isinstance(raw_key, str) or not raw_key:
        raise ValueError("key must be a non-empty string")
    if raw_key == " ":
        mod_tokens: list[str] = []
        key_token = " "
    elif raw_key == "+":
        mod_tokens = []
        key_token = "+"
    else:
        trimmed = raw_key.strip()
        if not trimmed:
            raise ValueError("key must not be empty")
        if trimmed == "+":
            mod_tokens = []
            key_token = "+"
        elif trimmed.endswith("++"):
            prefix = trimmed[:-2]
            if not prefix or prefix.endswith("+"):
                raise ValueError("Invalid key chord")
            parts = prefix.split("+")
            if any(not part.strip() for part in parts):
                raise ValueError("Invalid key chord")
            mod_tokens = [part.strip() for part in parts]
            key_token = "+"
        else:
            parts = trimmed.split("+")
            if any(not part.strip() for part in parts):
                raise ValueError("Invalid key chord")
            mod_tokens = [part.strip() for part in parts[:-1]]
            key_token = parts[-1].strip()

    extra = list(modifiers or [])
    if not allow_chord and (mod_tokens or extra):
        raise ValueError("Chords and modifiers are not supported for this operation")

    mod_set: set[str] = set()
    for token in [*mod_tokens, *extra]:
        normalized_mod = _normalize_pw_modifier(token)
        if normalized_mod is None:
            raise ValueError(f"Unknown modifier: {token}")
        mod_set.add(normalized_mod)

    if key_token == " ":
        main_key = "Space"
    elif key_token == "+":
        main_key = "+"
    else:
        lower = key_token.lower()
        if lower in {"controlormeta", "cmdorctrl"}:
            main_key = "Meta" if platform.system() == "Darwin" else "Control"
        elif lower in _PW_MODIFIER_ALIASES:
            main_key = _PW_MODIFIER_ALIASES[lower]
        elif lower in _PW_NAMED_KEYS:
            main_key = _PW_NAMED_KEYS[lower]
        elif (fn_match := _PW_FUNCTION_KEY_RE.match(key_token)) is not None:
            main_key = f"F{fn_match.group(1)}"
        elif len(key_token) == 1 and ord(key_token) >= 0x21:
            main_key = key_token
        else:
            raise ValueError(f"Unsupported key: {key_token}")

    ordered_mods = [mod for mod in _PW_MODIFIER_ORDER if mod in mod_set]
    display = "+".join([*ordered_mods, main_key])
    return ordered_mods, main_key, display


async def press_key(
    key: str,
    *,
    modifiers: list[str] | None = None,
    repeat: int = 1,
    hold_ms: int = 0,
    ref: str = "",
) -> dict[str, Any]:
    """Press a keyboard key or shortcut chord in the current browser tab."""
    if electron_browser_available():
        try:
            payload: dict[str, Any] = {
                "key": key,
                "modifiers": list(modifiers or []),
                "repeat": repeat,
                "holdMs": hold_ms,
            }
            if ref:
                payload["ref"] = ref
            timeout = max(30.0, (max(1, int(repeat)) * (max(0, int(hold_ms)) + 100)) / 1000.0 + 15.0)
            result = _sanitize_browser_result(
                await _electron_browser_rpc("keyPress", payload, timeout=timeout),
                "The browser could not send the keyboard input.",
                "浏览器无法发送键盘输入。",
            )
            if result.get("ok") is True:
                await _emit_electron_frame("key", result, target=str(result.get("key") or key), box=result.get("box"))
            return result
        except Exception as exc:
            logger.warning("Electron press_key failed (%s)", exc)
            return _electron_browser_failure(exc)
    if _ensure_playwright() is None:
        return {
            "ok": False,
            "error": browser_runtime_unavailable_message(),
            "code": "BROWSER_RUNTIME_UNAVAILABLE",
        }
    session = _get_session()
    if session._page is None:
        return _browser_failure(
            "NO_BROWSER_PAGE",
            "No page is open. Call browser_navigate first.",
            "当前没有打开的页面。请先调用 browser_navigate。",
        )
    try:
        return await session.press_key(
            key, modifiers=modifiers, repeat=repeat, hold_ms=hold_ms, ref=ref
        )
    except ValueError:
        return _browser_failure(
            "INVALID_KEY",
            "The requested keyboard key is invalid or unsupported.",
            "请求的键盘按键无效或不受支持。",
        )
    except Exception as exc:
        logger.warning("Playwright press_key failed: %s", exc)
        return _browser_failure(
            "BROWSER_KEY_FAILED",
            "The browser could not send the keyboard input.",
            "浏览器无法发送键盘输入。",
        )


async def key_down(key: str, *, ref: str = "") -> dict[str, Any]:
    """Press and hold a single keyboard key until key_up is called."""
    if electron_browser_available():
        try:
            payload: dict[str, Any] = {"key": key}
            if ref:
                payload["ref"] = ref
            result = _sanitize_browser_result(
                await _electron_browser_rpc("keyDown", payload),
                "The browser could not send the keyboard input.",
                "浏览器无法发送键盘输入。",
            )
            if result.get("ok") is True:
                await _emit_electron_frame("key", result, target=str(result.get("key") or key), box=result.get("box"))
            return result
        except Exception as exc:
            logger.warning("Electron key_down failed (%s)", exc)
            return _electron_browser_failure(exc)
    if _ensure_playwright() is None:
        return {
            "ok": False,
            "error": browser_runtime_unavailable_message(),
            "code": "BROWSER_RUNTIME_UNAVAILABLE",
        }
    session = _get_session()
    if session._page is None:
        return _browser_failure(
            "NO_BROWSER_PAGE",
            "No page is open. Call browser_navigate first.",
            "当前没有打开的页面。请先调用 browser_navigate。",
        )
    try:
        return await session.key_down(key, ref=ref)
    except ValueError:
        return _browser_failure(
            "INVALID_KEY",
            "The requested keyboard key is invalid or unsupported.",
            "请求的键盘按键无效或不受支持。",
        )
    except Exception as exc:
        logger.warning("Playwright key_down failed: %s", exc)
        return _browser_failure(
            "BROWSER_KEY_FAILED",
            "The browser could not send the keyboard input.",
            "浏览器无法发送键盘输入。",
        )


async def key_up(key: str) -> dict[str, Any]:
    """Release a single keyboard key previously held with key_down."""
    if electron_browser_available():
        try:
            result = _sanitize_browser_result(
                await _electron_browser_rpc("keyUp", {"key": key}),
                "The browser could not send the keyboard input.",
                "浏览器无法发送键盘输入。",
            )
            if result.get("ok") is True:
                await _emit_electron_frame("key", result, target=str(result.get("key") or key))
            return result
        except Exception as exc:
            logger.warning("Electron key_up failed (%s)", exc)
            return _electron_browser_failure(exc)
    if _ensure_playwright() is None:
        return {
            "ok": False,
            "error": browser_runtime_unavailable_message(),
            "code": "BROWSER_RUNTIME_UNAVAILABLE",
        }
    session = _get_session()
    if session._page is None:
        return _browser_failure(
            "NO_BROWSER_PAGE",
            "No page is open. Call browser_navigate first.",
            "当前没有打开的页面。请先调用 browser_navigate。",
        )
    try:
        return await session.key_up(key)
    except ValueError:
        return _browser_failure(
            "INVALID_KEY",
            "The requested keyboard key is invalid or unsupported.",
            "请求的键盘按键无效或不受支持。",
        )
    except Exception as exc:
        logger.warning("Playwright key_up failed: %s", exc)
        return _browser_failure(
            "BROWSER_KEY_FAILED",
            "The browser could not send the keyboard input.",
            "浏览器无法发送键盘输入。",
        )


async def type_keys(
    text: str, *, delay_ms: int = 0, ref: str = ""
) -> dict[str, Any]:
    """Send trusted per-character keystrokes to the focused browser element."""
    if electron_browser_available():
        try:
            payload: dict[str, Any] = {"text": text, "delayMs": delay_ms}
            if ref:
                payload["ref"] = ref
            timeout = max(30.0, (len(text) * max(int(delay_ms), 10)) / 1000.0 + 15.0)
            result = _sanitize_browser_result(
                await _electron_browser_rpc("keyType", payload, timeout=timeout),
                "The browser could not send the keyboard input.",
                "浏览器无法发送键盘输入。",
            )
            if result.get("ok") is True:
                await _emit_electron_frame("key", result, target=f"{len(text)} chars", box=result.get("box"))
            return result
        except Exception as exc:
            logger.warning("Electron type_keys failed (%s)", exc)
            return _electron_browser_failure(exc)
    if _ensure_playwright() is None:
        return {
            "ok": False,
            "error": browser_runtime_unavailable_message(),
            "code": "BROWSER_RUNTIME_UNAVAILABLE",
        }
    session = _get_session()
    if session._page is None:
        return _browser_failure(
            "NO_BROWSER_PAGE",
            "No page is open. Call browser_navigate first.",
            "当前没有打开的页面。请先调用 browser_navigate。",
        )
    try:
        return await session.type_keys(text, delay_ms=delay_ms, ref=ref)
    except ValueError:
        return _browser_failure(
            "INVALID_KEY",
            "The requested keyboard key is invalid or unsupported.",
            "请求的键盘按键无效或不受支持。",
        )
    except Exception as exc:
        logger.warning("Playwright type_keys failed: %s", exc)
        return _browser_failure(
            "BROWSER_KEY_FAILED",
            "The browser could not send the keyboard input.",
            "浏览器无法发送键盘输入。",
        )


async def prepare_file_upload(*, chooser_id: str = "", ref: str = "") -> dict[str, Any]:
    """Resolve a browser file-input target without opening a native picker."""
    chooser_id = str(chooser_id or "").strip()
    ref = str(ref or "").strip()
    if electron_browser_available():
        try:
            return _sanitize_browser_result(
                await _electron_browser_rpc(
                    "prepareUpload",
                    {"chooserId": chooser_id, "ref": ref},
                    timeout=15.0,
                ),
                "The browser upload target could not be prepared.",
                "无法准备浏览器上传目标。",
            )
        except Exception as exc:
            logger.warning("Electron prepare_file_upload failed (%s)", exc)
            return _electron_browser_failure(exc)
    if chooser_id:
        return _browser_failure(
            "CHOOSER_ID_UNSUPPORTED",
            "chooser_id is supported only by the Electron desktop browser.",
            "chooser_id 仅受 Electron 桌面浏览器支持。",
        )
    if not ref:
        return _browser_failure(
            "ELEMENT_REF_REQUIRED",
            "ref is required outside Electron.",
            "在 Electron 之外使用时必须提供 ref。",
        )
    if _ensure_playwright() is None:
        return {
            "ok": False,
            "error": browser_runtime_unavailable_message(),
            "code": "BROWSER_RUNTIME_UNAVAILABLE",
        }
    try:
        return await _get_session().prepare_file_upload(ref)
    except Exception as exc:
        logger.warning("Playwright prepare_file_upload failed: %s", exc)
        return _browser_failure(
            "PREPARE_UPLOAD_FAILED",
            "The browser upload target could not be prepared.",
            "无法准备浏览器上传目标。",
        )


async def set_input_files(target: dict[str, Any], files: list[dict[str, Any]]) -> dict[str, Any]:
    """Apply files to an approved browser input after transport-side revalidation."""
    if electron_browser_available():
        try:
            return _sanitize_browser_result(
                await _electron_browser_rpc(
                    "setInputFiles",
                    {
                        "targetId": str(target.get("id") or ""),
                        "tabId": str(target.get("tabId") or ""),
                        "files": files,
                    },
                    timeout=90.0,
                ),
                "The browser could not attach the approved files.",
                "浏览器无法附加已批准的文件。",
            )
        except Exception as exc:
            logger.warning("Electron set_input_files failed (%s)", exc)
            return _electron_browser_failure(exc)
    if _ensure_playwright() is None:
        return {
            "ok": False,
            "error": browser_runtime_unavailable_message(),
            "code": "BROWSER_RUNTIME_UNAVAILABLE",
        }
    try:
        return await _get_session().set_input_files(
            target,
            [str(item.get("path") or "") for item in files],
        )
    except Exception as exc:
        logger.warning("Playwright set_input_files failed: %s", exc)
        return _browser_failure(
            "SET_INPUT_FILES_FAILED",
            "The browser could not attach the approved files.",
            "浏览器无法附加已批准的文件。",
        )


async def wait_for_page(*, selector: str = "", text: str = "", url_contains: str = "", timeout_ms: int = 5000) -> dict[str, Any]:
    """Wait until a current-page condition is true."""
    if electron_browser_available():
        try:
            return _sanitize_browser_result(
                await _electron_browser_rpc(
                    "waitFor",
                    {"selector": selector, "text": text, "urlContains": url_contains, "timeoutMs": timeout_ms},
                    timeout=max(2.0, min(35.0, float(timeout_ms or 5000) / 1000.0 + 5.0)),
                ),
                "Timed out waiting for the page condition.",
                "等待页面条件时超时。",
            )
        except Exception as exc:
            logger.warning("Electron wait_for failed (%s)", exc)
            return _electron_browser_failure(exc)
    if _ensure_playwright() is None:
        return {
            "ok": False,
            "error": browser_runtime_unavailable_message(),
            "code": "BROWSER_RUNTIME_UNAVAILABLE",
        }
    session = _get_session()
    if session._page is None:
        return _browser_failure(
            "NO_BROWSER_PAGE",
            "No page is open. Call browser_navigate first.",
            "当前没有打开的页面。请先调用 browser_navigate。",
        )
    try:
        return await session.wait_for(selector=selector, text=text, url_contains=url_contains, timeout_ms=timeout_ms)
    except Exception as exc:
        logger.warning("Playwright wait_for failed: %s", exc)
        return _browser_failure(
            "BROWSER_WAIT_FAILED",
            "The browser could not wait for the page condition.",
            "浏览器无法等待页面条件。",
        )


async def network_log(*, max_entries: int = 40) -> dict[str, Any]:
    """Return recent resource/XHR/fetch URLs visible to the current page."""
    if electron_browser_available():
        try:
            return _sanitize_browser_result(
                await _electron_browser_rpc(
                    "networkLog", {"maxEntries": max_entries}, timeout=10.0
                ),
                "The browser network log could not be read.",
                "无法读取浏览器网络日志。",
            )
        except Exception as exc:
            logger.warning("Electron network_log failed (%s)", exc)
            return _electron_browser_failure(exc, entries=[])
    if _ensure_playwright() is None:
        return {
            "ok": False,
            "error": browser_runtime_unavailable_message(),
            "code": "BROWSER_RUNTIME_UNAVAILABLE",
            "entries": [],
        }
    session = _get_session()
    if session._page is None:
        return _browser_failure(
            "NO_BROWSER_PAGE",
            "No page is open. Call browser_navigate first.",
            "当前没有打开的页面。请先调用 browser_navigate。",
            entries=[],
        )
    try:
        return await session.network_log(max_entries=max_entries)
    except Exception as exc:
        logger.warning("Playwright network_log failed: %s", exc)
        return _browser_failure(
            "BROWSER_NETWORK_LOG_FAILED",
            "The browser network log could not be read.",
            "无法读取浏览器网络日志。",
            entries=[],
        )


async def scroll_page(
    *,
    delta_x: int = 0,
    delta_y: int = 500,
    x: int | None = None,
    y: int | None = None,
    ref: str = "",
) -> dict[str, Any]:
    """Scroll the current page by *delta_x* / *delta_y* pixels."""
    if electron_browser_available():
        try:
            payload: dict[str, Any] = {"deltaX": delta_x, "deltaY": delta_y}
            if x is not None:
                payload["x"] = x
            if y is not None:
                payload["y"] = y
            if ref:
                payload["ref"] = ref
            return _sanitize_browser_result(
                await _electron_browser_rpc("scroll", payload),
                "The browser page could not be scrolled.",
                "无法滚动浏览器页面。",
            )
        except Exception as exc:
            logger.warning("Electron scroll failed (%s)", exc)
            return _electron_browser_failure(exc)
    if _ensure_playwright() is None:
        return {
            "ok": False,
            "error": browser_runtime_unavailable_message(),
            "code": "BROWSER_RUNTIME_UNAVAILABLE",
        }
    session = _get_session()
    if not await session._wait_for_control():
        return {
            "ok": False,
            "error": _user_control_message(),
            "code": "BROWSER_USER_CONTROLLED",
        }
    if session._page is None:
        return _browser_failure(
            "NO_BROWSER_PAGE",
            "No page is open. Call browser_navigate first.",
            "当前没有打开的页面。请先调用 browser_navigate。",
        )
    try:
        ref_entry = session._snapshot_ref_entry(ref) if ref else None
        session._invalidate_snapshot()
        page = await session.page()
        px = x
        py = y
        ref_locator = None
        probe_frame = page.main_frame
        if ref:
            if ref_entry and ref_entry.get("nested") and ref_entry.get("frame") is not None:
                probe_frame = ref_entry["frame"]
            ref_locator = probe_frame.locator(f'[data-cyrene-ref="{ref.removeprefix("e")}"]')
            box = await ref_locator.bounding_box()
            if box is None:
                return _browser_failure(
                    "TARGET_NOT_FOUND",
                    "The browser scroll target was not found.",
                    "未找到浏览器滚动目标。",
                )
            px = round(box["x"] + box["width"] / 2)
            py = round(box["y"] + box["height"] / 2)
        if px is None or py is None:
            viewport = page.viewport_size or {"width": 1280, "height": 720}
            px = round(viewport["width"] / 2) if px is None else px
            py = round(viewport["height"] / 2) if py is None else py
        probe_id = f"cyrene-scroll-{time.monotonic_ns()}"
        if ref_locator is not None and ref_entry and ref_entry.get("nested"):
            before = await ref_locator.evaluate(
                _BROWSER_SCROLL_REF_TARGET_JS,
                [delta_x, delta_y, probe_id],
            )
        else:
            before = await page.evaluate(
                _BROWSER_SCROLL_POINT_TARGET_JS,
                [px, py, delta_x, delta_y, probe_id],
            )
        await page.mouse.move(px, py)
        await page.mouse.wheel(delta_x, delta_y)
        await page.wait_for_timeout(100)
        after = await probe_frame.evaluate(
            _BROWSER_SCROLL_RESULT_JS,
            probe_id,
        )
        actual_delta_x = after.get("scrollLeft", 0) - before.get("scrollLeft", 0) if before.get("found") and after.get("found") else 0
        actual_delta_y = after.get("scrollTop", 0) - before.get("scrollTop", 0) if before.get("found") and after.get("found") else 0
        return {
            "ok": True,
            "moved": actual_delta_x != 0 or actual_delta_y != 0,
            "actualDeltaX": actual_delta_x,
            "actualDeltaY": actual_delta_y,
            "target": {key: before.get(key, "") for key in ("tag", "id", "ref")} if before.get("found") else None,
            "x": px,
            "y": py,
        }
    except Exception as exc:
        logger.warning("Playwright scroll failed: %s", exc)
        return _browser_failure(
            "BROWSER_SCROLL_FAILED",
            "The browser page could not be scrolled.",
            "无法滚动浏览器页面。",
        )


async def list_tabs() -> dict[str, Any]:
    """List Electron browser tabs. Playwright fallback exposes only one page."""
    if electron_browser_available():
        try:
            return _sanitize_browser_result(
                await _electron_browser_rpc("state", {}, timeout=10.0),
                "The browser tabs could not be listed.",
                "无法列出浏览器标签页。",
            )
        except Exception as exc:
            logger.warning("Electron tab listing failed: %s", exc)
            return _electron_browser_failure(exc, tabs=[])
    session = _get_session()
    if session._page is None:
        return {"ok": True, "tabs": [], "activeTabId": "", "activeTab": None}
    tab = {
        "id": "playwright",
        "title": "",
        "url": session._safe_url(),
        "active": True,
        "loading": False,
        "canGoBack": False,
        "canGoForward": False,
        "muted": False,
        "audible": False,
    }
    return {"ok": True, "tabs": [tab], "activeTabId": "playwright", "activeTab": tab}


async def new_tab(url: str = "about:blank") -> dict[str, Any]:
    """Create and activate a new Electron browser tab."""
    if not electron_browser_available():
        return _browser_failure(
            "MULTIPLE_TABS_UNAVAILABLE",
            "Multiple browser tabs are only available in the Electron desktop browser.",
            "仅 Electron 桌面浏览器支持多个浏览器标签页。",
        )
    target = normalize_url_for_browser_tab(url)
    if target != "about:blank":
        try:
            _check_url(target)
        except SSRFBlockedError as exc:
            return {
                "ok": False,
                "error": str(exc),
                "code": "NAVIGATION_URL_BLOCKED",
            }
    try:
        result = await _electron_browser_rpc("createTab", {"url": target, "activate": True})
        active = result.get("activeTab") if isinstance(result, dict) else None
        if isinstance(active, dict):
            await _emit_electron_frame("new_tab", active)
        return _sanitize_browser_result(
            result,
            "The browser tab could not be created.",
            "无法创建浏览器标签页。",
        )
    except Exception as exc:
        logger.warning("Electron tab creation failed: %s", exc)
        return _electron_browser_failure(exc)


def normalize_url_for_browser_tab(url: str) -> str:
    value = str(url or "").strip() or "about:blank"
    if value == "about:blank":
        return value
    return _normalize_http_url(value)


async def select_tab(tab_id: str) -> dict[str, Any]:
    """Activate an Electron browser tab by id."""
    if not electron_browser_available():
        return _browser_failure(
            "MULTIPLE_TABS_UNAVAILABLE",
            "Multiple browser tabs are only available in the Electron desktop browser.",
            "仅 Electron 桌面浏览器支持多个浏览器标签页。",
        )
    try:
        result = await _electron_browser_rpc("activateTab", {"tabId": str(tab_id or "")})
        active = result.get("activeTab") if isinstance(result, dict) else None
        if isinstance(active, dict):
            await _emit_electron_frame("select_tab", active)
        return _sanitize_browser_result(
            result,
            "The browser tab could not be selected.",
            "无法选择浏览器标签页。",
        )
    except Exception as exc:
        logger.warning("Electron tab selection failed: %s", exc)
        return _electron_browser_failure(exc)


async def close_tab(tab_id: str = "") -> dict[str, Any]:
    """Close an Electron browser tab by id, or the active tab when omitted."""
    if not electron_browser_available():
        return _browser_failure(
            "MULTIPLE_TABS_UNAVAILABLE",
            "Multiple browser tabs are only available in the Electron desktop browser.",
            "仅 Electron 桌面浏览器支持多个浏览器标签页。",
        )
    try:
        return _sanitize_browser_result(
            await _electron_browser_rpc("closeTab", {"tabId": str(tab_id or "")}),
            "The browser tab could not be closed.",
            "无法关闭浏览器标签页。",
        )
    except Exception as exc:
        logger.warning("Electron tab close failed: %s", exc)
        return _electron_browser_failure(exc)


# ---------------------------------------------------------------------------
# Playwright availability
# ---------------------------------------------------------------------------


def _ensure_playwright() -> Any:
    """Lazy-check if Playwright is importable."""
    global _PLAYWRIGHT_AVAILABLE
    if _PLAYWRIGHT_AVAILABLE is False:
        return None
    if _PLAYWRIGHT_AVAILABLE is None:
        try:
            import playwright  # noqa: F401
            _PLAYWRIGHT_AVAILABLE = True
        except ImportError:
            _PLAYWRIGHT_AVAILABLE = False
            return None
    return True
