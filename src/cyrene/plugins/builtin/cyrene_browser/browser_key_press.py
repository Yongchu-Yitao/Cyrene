"""Tool implementation for browser_key_press."""

from __future__ import annotations

from typing import Any

from cyrene.core.plugin import PluginContext
from cyrene.plugins.native_runtime import plugin_localized

TOOL_NAME = "browser_key_press"
TOOL_DEF = {
    "type": "function",
    "function": {
        "name": TOOL_NAME,
        "description": (
            "Press a keyboard key or shortcut in the current browser tab "
            "(e.g. Enter, Escape, Tab, Space, ArrowDown, Control+a, Shift+Tab). "
            "Works on any focused element, page, or canvas. Supports optional "
            "modifiers, repeat count, hold_ms, and ref to focus an element first."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "key": {
                    "type": "string",
                    "description": (
                        "Key or shortcut chord to press (e.g. 'Enter', 'Escape', "
                        "'Tab', 'Space', 'ArrowDown', 'Control+a', 'Shift+Tab', 'w')."
                    ),
                },
                "modifiers": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional extra modifiers such as Shift, Control, Alt, Meta, or ControlOrMeta.",
                },
                "repeat": {
                    "type": "integer",
                    "description": "Number of times to press the key (1-50). Default 1.",
                },
                "hold_ms": {
                    "type": "integer",
                    "description": "Milliseconds to hold the key down on each press (0-5000). Default 0.",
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


async def _tool_browser_key_press(args: dict[str, Any], context: PluginContext) -> str:
    from .runtime import press_key

    raw_key = args.get("key")
    if not isinstance(raw_key, str) or (raw_key != " " and not raw_key.strip()):
        return plugin_localized(
            context,
            "Key press failed: a non-empty key is required.",
            "按键失败：必须提供非空按键名称。",
        )
    key = " " if raw_key == " " else raw_key.strip()

    raw_modifiers = args.get("modifiers")
    modifiers: list[str] = []
    if raw_modifiers is not None:
        if not isinstance(raw_modifiers, list) or not all(
            isinstance(item, str) and item.strip() for item in raw_modifiers
        ):
            return plugin_localized(
                context,
                "Key press failed: modifiers must be a list of non-empty strings.",
                "按键失败：modifiers 必须是非空字符串列表。",
            )
        modifiers = [item.strip() for item in raw_modifiers]

    raw_repeat = args.get("repeat")
    if raw_repeat is None:
        repeat = 1
    elif isinstance(raw_repeat, bool):
        return plugin_localized(
            context,
            "Key press failed: repeat must be an integer between 1 and 50.",
            "按键失败：repeat 必须是 1 到 50 之间的整数。",
        )
    else:
        try:
            repeat = int(raw_repeat)
        except (ValueError, TypeError):
            return plugin_localized(
                context,
                "Key press failed: repeat must be an integer between 1 and 50.",
                "按键失败：repeat 必须是 1 到 50 之间的整数。",
            )
        if repeat < 1 or repeat > 50:
            return plugin_localized(
                context,
                "Key press failed: repeat must be an integer between 1 and 50.",
                "按键失败：repeat 必须是 1 到 50 之间的整数。",
            )

    raw_hold = args.get("hold_ms")
    if raw_hold is None:
        hold_ms = 0
    elif isinstance(raw_hold, bool):
        return plugin_localized(
            context,
            "Key press failed: hold_ms must be an integer between 0 and 5000.",
            "按键失败：hold_ms 必须是 0 到 5000 之间的整数。",
        )
    else:
        try:
            hold_ms = int(raw_hold)
        except (ValueError, TypeError):
            return plugin_localized(
                context,
                "Key press failed: hold_ms must be an integer between 0 and 5000.",
                "按键失败：hold_ms 必须是 0 到 5000 之间的整数。",
            )
        if hold_ms < 0 or hold_ms > 5000:
            return plugin_localized(
                context,
                "Key press failed: hold_ms must be an integer between 0 and 5000.",
                "按键失败：hold_ms 必须是 0 到 5000 之间的整数。",
            )

    ref = str(args.get("ref") or "").strip()
    result = await press_key(
        key,
        modifiers=modifiers,
        repeat=repeat,
        hold_ms=hold_ms,
        ref=ref,
    )
    if result.get("ok"):
        display = str(result.get("key") or ("Space" if key == " " else key))
        if repeat > 1:
            return plugin_localized(
                context,
                "Pressed {key} ({repeat}x).\nURL: {url}\nTitle: {title}",
                "已按下 {key}（{repeat} 次）。\n网址：{url}\n标题：{title}",
                key=display,
                repeat=repeat,
                url=result.get("url", "—"),
                title=result.get("title", "—"),
            )
        return plugin_localized(
            context,
            "Pressed {key}.\nURL: {url}\nTitle: {title}",
            "已按下 {key}。\n网址：{url}\n标题：{title}",
            key=display,
            url=result.get("url", "—"),
            title=result.get("title", "—"),
        )
    from .browser_output import browser_error_text

    return plugin_localized(
        context,
        "Key press failed: {error}",
        "按键失败：{error}",
        error=browser_error_text(
            result,
            context,
            "The browser could not send the keyboard input.",
            "浏览器无法发送键盘输入。",
        ),
    )


handler = _tool_browser_key_press

__all__ = ["TOOL_NAME", "TOOL_DEF", "handler", "_tool_browser_key_press"]
