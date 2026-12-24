"""Tool implementation for browser_key_type."""

from __future__ import annotations

from typing import Any

from cyrene.core.plugin import PluginContext
from cyrene.plugins.native_runtime import plugin_localized

TOOL_NAME = "browser_key_type"
TOOL_DEF = {
    "type": "function",
    "function": {
        "name": TOOL_NAME,
        "description": (
            "Send trusted keystrokes for a text string to the currently focused "
            "page element without clearing existing text. Use for canvas, "
            "terminals, code editors, OTP inputs, or custom key listeners where "
            "browser_type or browser_type_ref cannot be used."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "Text string to send as keystrokes (up to 4000 characters). Whitespace and newlines are preserved.",
                },
                "delay_ms": {
                    "type": "integer",
                    "description": "Delay in milliseconds between characters (0-200). Default 0.",
                },
                "ref": {
                    "type": "string",
                    "description": "Optional element ref from browser_snapshot to focus before typing.",
                },
            },
            "required": ["text"],
        },
    },
}


async def _tool_browser_key_type(args: dict[str, Any], context: PluginContext) -> str:
    from .runtime import type_keys

    text = args.get("text")
    if not isinstance(text, str) or not text:
        return plugin_localized(
            context,
            "Key typing failed: text must be a non-empty string.",
            "键入失败：text 必须是非空字符串。",
        )
    if len(text) > 4000:
        return plugin_localized(
            context,
            "Key typing failed: text length must not exceed 4000 characters.",
            "键入失败：text 长度不能超过 4000 个字符。",
        )

    raw_delay = args.get("delay_ms")
    if raw_delay is None:
        delay_ms = 0
    elif isinstance(raw_delay, bool):
        return plugin_localized(
            context,
            "Key typing failed: delay_ms must be an integer between 0 and 200.",
            "键入失败：delay_ms 必须是 0 到 200 之间的整数。",
        )
    else:
        try:
            delay_ms = int(raw_delay)
        except (ValueError, TypeError):
            return plugin_localized(
                context,
                "Key typing failed: delay_ms must be an integer between 0 and 200.",
                "键入失败：delay_ms 必须是 0 到 200 之间的整数。",
            )
        if delay_ms < 0 or delay_ms > 200:
            return plugin_localized(
                context,
                "Key typing failed: delay_ms must be an integer between 0 and 200.",
                "键入失败：delay_ms 必须是 0 到 200 之间的整数。",
            )

    if len(text) * delay_ms > 30000:
        return plugin_localized(
            context,
            "Key typing failed: total typing delay must not exceed 30000ms.",
            "键入失败：总输入延迟不能超过 30000 毫秒。",
        )

    ref = str(args.get("ref") or "").strip()
    result = await type_keys(text, delay_ms=delay_ms, ref=ref)
    if result.get("ok"):
        length = int(result.get("length") or len(text))
        return plugin_localized(
            context,
            "Sent {length} keystrokes.\nURL: {url}\nTitle: {title}",
            "已发送 {length} 个字符的按键输入。\n网址：{url}\n标题：{title}",
            length=length,
            url=result.get("url", "—"),
            title=result.get("title", "—"),
        )
    from .browser_output import browser_error_text

    return plugin_localized(
        context,
        "Key typing failed: {error}",
        "键入失败：{error}",
        error=browser_error_text(
            result,
            context,
            "The browser could not send the keyboard input.",
            "浏览器无法发送键盘输入。",
        ),
    )


handler = _tool_browser_key_type

__all__ = ["TOOL_NAME", "TOOL_DEF", "handler", "_tool_browser_key_type"]
