"""Tool implementation for browser_key_down."""

from __future__ import annotations

from typing import Any

from cyrene.core.plugin import PluginContext
from cyrene.plugins.native_runtime import plugin_localized

TOOL_NAME = "browser_key_down"
TOOL_DEF = {
    "type": "function",
    "function": {
        "name": TOOL_NAME,
        "description": (
            "Press and hold a keyboard key in the current browser tab until "
            "browser_key_up is called. Useful for modifier-clicks (such as "
            "holding Shift), games, or continuous controls."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "key": {
                    "type": "string",
                    "description": "Single key to hold down (e.g. 'Shift', 'Control', 'ArrowRight', 'Space', 'w').",
                },
                "ref": {
                    "type": "string",
                    "description": "Optional element ref from browser_snapshot to focus before pressing.",
                },
            },
            "required": ["key"],
        },
    },
}


async def _tool_browser_key_down(args: dict[str, Any], context: PluginContext) -> str:
    from .runtime import key_down

    raw_key = args.get("key")
    if not isinstance(raw_key, str) or (raw_key != " " and not raw_key.strip()):
        return plugin_localized(
            context,
            "Key down failed: a non-empty key is required.",
            "按住按键失败：必须提供非空按键名称。",
        )
    key = " " if raw_key == " " else raw_key.strip()
    ref = str(args.get("ref") or "").strip()
    result = await key_down(key, ref=ref)
    if result.get("ok"):
        display = str(result.get("key") or ("Space" if key == " " else key))
        return plugin_localized(
            context,
            "Holding {key}.\nURL: {url}\nTitle: {title}",
            "已按住 {key}。\n网址：{url}\n标题：{title}",
            key=display,
            url=result.get("url", "—"),
            title=result.get("title", "—"),
        )
    from .browser_output import browser_error_text

    return plugin_localized(
        context,
        "Key down failed: {error}",
        "按住按键失败：{error}",
        error=browser_error_text(
            result,
            context,
            "The browser could not send the keyboard input.",
            "浏览器无法发送键盘输入。",
        ),
    )


handler = _tool_browser_key_down

__all__ = ["TOOL_NAME", "TOOL_DEF", "handler", "_tool_browser_key_down"]
