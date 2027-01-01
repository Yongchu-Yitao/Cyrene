"""Authoring tools for the unified editable PluginPack framework."""

from __future__ import annotations

import ast
import difflib
import hashlib
import html
import json
import re
import secrets
import time
from pathlib import Path
from typing import Any

from cyrene.core.permission import run_has_full_access
from cyrene.core.plugin.context import run_context_data
from cyrene.core.plugin import PluginContext, application_plugin_scope
from cyrene.core.plugin.extensions import SETUP_SYNC_ERROR
from cyrene.plugins.management import (
    pack_status, plugin_status,
    delete_source, update_activation,
)
from cyrene.plugins.native_runtime import (
    plugin_language,
    plugin_localized,
    resolve_workspace_path,
)

from cyrene.plugins.validation import (
    LEGACY_PROTOCOL_ERROR, validate_pack_directory, validate_plugin_source,
    validate_standalone_plugin,
)

from .guides_and_templates import (
    AUTHORING_GUIDE,
    AUTHORING_GUIDE_ZH,
    GUIDE_TOPICS,
    get_topic_guide,
)
from .scaffold_templates import (
    EXTRA_SCAFFOLD_TYPES,
    append_update_permission_status,
    apply_install_permissions,
    build_extra_scaffold_files,
    dispatch_runtime_manage_action,
    inspect_pack_runtime_async,
    install_permission_boundary as install_permission_boundary,
    manage_plugins_permission_boundary as manage_plugins_permission_boundary,
)

SCAFFOLD_TYPES = (
    "standalone_tool",
    "tool_pack",
    "model_plugin",
    "context_plugin",
    "application_plugin",
    "ui_plugin",
    "full_pack",
    *EXTRA_SCAFFOLD_TYPES,
)


def _json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, default=str)





_VALIDATION_ZH = {
    SETUP_SYNC_ERROR: "setup/application_setup 必须是同步函数（使用 def，不使用 async def）；异步操作放在工具 handler、Hook 或应用 startup 回调中。",
    LEGACY_PROTOCOL_ERROR: "旧版 plugin.json 协议已废弃；请读取 PluginAuthoringGuide，将源码迁移为 Plugin / PluginPack。",
    "standalone Plugin must be a Python file": "独立 Plugin 必须是 Python 文件",
    "standalone module must construct Plugin and expose it as plugin": "独立模块必须构造 Plugin，并通过 plugin 导出",
    "Plugin kind must be tool or model": "Plugin kind 必须是 tool 或 model",
    "metadata is dynamic; i18n requires runtime validation": "metadata 为动态值；i18n 需要在运行时验证",
    "Plugin metadata.i18n must be an object": "Plugin metadata.i18n 必须是对象",
    "standalone Plugin filename cannot start with . or _": "独立 Plugin 文件名不能以 . 或 _ 开头",
    "PluginPack directory requires __init__.py": "PluginPack 目录必须包含 __init__.py",
    "__init__.py must construct PluginPack and expose it as plugin_pack": "__init__.py 必须构造 PluginPack，并通过 plugin_pack 导出",
    "metadata is dynamic; frontend contributions require runtime validation": "metadata 为动态值；前端贡献需要在运行时验证",
    "__init__.py must expose the PluginPack as plugin_pack": "__init__.py 必须通过 plugin_pack 导出 PluginPack",
    "PluginPack id contains unsupported characters": "PluginPack id 包含不支持的字符",
    "metadata.frontend_views must be an array": "metadata.frontend_views 必须是数组",
    "each frontend view must be an object": "每个前端视图都必须是对象",
    "metadata.project_tools must be an array": "metadata.project_tools 必须是数组",
    "each project tool must be an object": "每个项目工具都必须是对象",
    "Plugin source does not exist": "Plugin 源码不存在",
}


def _validation_message(message: Any, context: PluginContext) -> str:
    english = str(message or "")
    chinese = _VALIDATION_ZH.get(english)
    dynamic = (
        ("invalid or duplicate frontend view id: ", "前端视图 id 无效或重复："),
        ("frontend view entry does not exist inside the pack: ", "PluginPack 内不存在该前端视图入口："),
        ("invalid or duplicate project tool id: ", "项目工具 id 无效或重复："),
    )
    if chinese is None:
        for prefix, translated in dynamic:
            if english.startswith(prefix):
                chinese = translated + english[len(prefix):]
                break
    if chinese is None and english.startswith("frontend view ") and english.endswith(" i18n must be an object"):
        identity = english[len("frontend view "):-len(" i18n must be an object")]
        chinese = f"前端视图 {identity} 的 i18n 必须是对象"
    if chinese is None and english.startswith("project tool "):
        chinese = "项目工具验证失败：" + english[len("project tool "):]
    if chinese is None:
        chinese = "Plugin 验证详情：" + english
    return plugin_localized(context, english, chinese)


def _localized_validation(value: dict[str, Any], context: PluginContext) -> dict[str, Any]:
    result = dict(value)
    for field in ("errors", "warnings"):
        items = result.get(field)
        if isinstance(items, list):
            result[field] = [_validation_message(item, context) for item in items]
    return result


def _component_identifier(value: str, suffix: str = "") -> str:
    words = re.findall(r"[A-Za-z0-9]+", value)
    base = "".join(word[:1].upper() + word[1:] for word in words) or "Custom"
    if base[0].isdigit():
        base = f"Plugin{base}"
    return f"{base}{suffix}"


def _plugin_i18n(name: str, description: str) -> str:
    return repr({
        "en": {"name": name, "description": description},
        "zh": {"name": name, "description": description},
    })


def _tool_source(plugin_name: str, name: str, description: str, *, standalone: bool, inline_view: bool = False) -> str:
    export = "plugin" if standalone else "TOOL_PLUGIN"
    presentation = (
        '        "presentation": {"kind": "plugin_view", "view_id": "main", "state": {"message": arguments["message"]}},\n'
        if inline_view else ""
    )
    return f'''"""Tool Plugin generated by Cyrene."""

from cyrene.core.plugin import Plugin, PluginContext


async def run(arguments: dict, context: PluginContext) -> dict:
    """Replace this starter behavior with the tool implementation."""
    return {{
        "ok": True,
        "message": str(arguments.get("message") or ""),
        "workspace": str(context.workspace or ""),
{presentation}    }}


{export} = Plugin(
    name={plugin_name!r},
    description={description!r},
    input_schema={{
        "type": "object",
        "properties": {{"message": {{"type": "string"}}}},
        "required": ["message"],
        "additionalProperties": False,
    }},
    handler=run,
    allow_parallel=True,
    metadata={{
        "agent_exposure": "discoverable",
        "i18n": {_plugin_i18n(name, description)},
    }},
)

__all__ = [{export!r}, "run"]
'''


def _model_source(plugin_name: str, provider_id: str, name: str, description: str) -> str:
    return f'''"""OpenAI-compatible model Provider generated by Cyrene."""

from __future__ import annotations

import time
from collections.abc import Mapping

import httpx

from cyrene.core.plugin import Plugin, PluginContext


def _connection(context: PluginContext) -> Mapping:
    value = context.services.get("model_connection") or context.data.get("model_connection")
    return value if isinstance(value, Mapping) else {{}}


async def run(arguments: dict, context: PluginContext) -> dict:
    connection = _connection(context)
    base_url = str(connection.get("base_url") or "http://localhost:8000/v1").rstrip("/")
    api_key = str(connection.get("api_key") or "")
    headers = {{"Content-Type": "application/json"}}
    if api_key:
        headers["Authorization"] = f"Bearer {{api_key}}"
    operation = str(arguments.get("operation") or "complete")
    timeout = float(connection.get("timeout") or 180)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        if operation == "list_models":
            response = await client.get(f"{{base_url}}/models", headers=headers)
            response.raise_for_status()
            body = response.json()
            items = body.get("data", []) if isinstance(body, Mapping) else []
            models = [
                {{"id": str(item.get("id")), "model": str(item.get("id")), "name": str(item.get("id"))}}
                for item in items if isinstance(item, Mapping) and item.get("id")
            ]
            return {{"provider": {provider_id!r}, "models": models}}
        payload = {{
            "model": str(arguments.get("model") or connection.get("model") or ""),
            "messages": arguments["messages"],
            "stream": False,
        }}
        for key in ("tools", "tool_choice", "max_tokens", "temperature", "response_format"):
            if arguments.get(key) is not None:
                payload[key] = arguments[key]
        started = time.perf_counter()
        endpoint = f"{{base_url}}/chat/completions"
        response = await client.post(endpoint, headers=headers, json=payload)
        response.raise_for_status()
        body = response.json()
    choices = body.get("choices", []) if isinstance(body, Mapping) else []
    choice = choices[0] if choices and isinstance(choices[0], Mapping) else {{}}
    message = choice.get("message") if isinstance(choice.get("message"), Mapping) else {{}}
    return {{
        "content": str(message.get("content") or ""),
        "reasoning": str(message.get("reasoning_content") or ""),
        "tool_calls": list(message.get("tool_calls") or []),
        "finish_reason": str(choice.get("finish_reason") or ""),
        "usage": dict(body.get("usage") or {{}}),
        "model": str(body.get("model") or payload["model"]),
        "response_id": str(body.get("id") or ""),
        "latency_ms": (time.perf_counter() - started) * 1000,
        "endpoint": endpoint,
    }}


MODEL_PLUGIN = Plugin(
    name={plugin_name!r},
    description={description!r},
    kind="model",
    handler=run,
    timeout_seconds=180,
    input_schema={{
        "type": "object",
        "properties": {{
            "operation": {{"type": "string", "enum": ["complete", "list_models"], "default": "complete"}},
            "messages": {{"type": "array"}}, "model": {{"type": "string"}},
            "tools": {{"type": "array"}}, "tool_choice": {{}},
            "max_tokens": {{"type": "integer"}}, "temperature": {{"type": "number"}},
            "response_format": {{"type": "object"}},
        }},
        "anyOf": [
            {{"required": ["messages"], "properties": {{"operation": {{"const": "complete"}}}}}},
            {{"required": ["operation"], "properties": {{"operation": {{"const": "list_models"}}}}}},
        ],
        "additionalProperties": False,
    }},
    metadata={{
        "provider": {{
            "id": {provider_id!r}, "name": {name!r}, "adapter": "openai_compatible",
            "default_base_url": "http://localhost:8000/v1", "auth_type": "optional",
            "capabilities": ["chat", "tools"], "supports_discovery": True,
        }},
        "i18n": {_plugin_i18n(name, description)},
    }},
)

__all__ = ["MODEL_PLUGIN", "run"]
'''


def _context_source(pack_id: str, name: str) -> str:
    hook_id = f"{pack_id}-session-start"
    plugin_id = f"{pack_id}.mount"
    mounted = f"## {name}\nReplace this text with plugin context."
    return f'''"""Session context Plugin generated by Cyrene."""

from cyrene.core.hook import SESSION_START, HookEvent
from cyrene.core.plugin import PluginSetupContext


def setup_context(context: PluginSetupContext) -> None:
    async def mount(_event: HookEvent) -> dict[str, str]:
        # Keep SessionStart output stable. Use TurnStart for per-turn values;
        # attach a cache fingerprint provider for mutable stable dependencies.
        return {{"context": {mounted!r}}}

    existing = {{item.id for item in context.hooks.list()}}
    if {hook_id!r} in existing:
        context.hooks.bind_plugin({plugin_id!r}, mount, replace=True)
        return
    context.hooks.register(
        SESSION_START,
        mount,
        plugin_id={plugin_id!r},
        hook_id={hook_id!r},
        root_only=True,
        failure_policy="open",
    )


__all__ = ["setup_context"]
'''


def _ui_contributions(
    name: str, description: str, metadata_lines: list[str], include_ui: bool, include_settings: bool,
) -> tuple[list[str], list[str]]:
    plugin_imports: list[str] = []
    contrib_items: list[str] = []
    if include_ui:
        plugin_imports.extend([
            "WORKBENCH_SURFACE",
            "WorkbenchSurfaceContribution",
            "WorkbenchSurfaceRenderer",
        ])
        metadata_lines.extend([
            '"frontend_views": ({',
            f'    "id": "main", "entry": "ui/index.html", "title": {name!r},',
            f'    "i18n": {{"en": {{"title": {name!r}}}, "zh": {{"title": {name!r}}}}},',
            "},),",
            '"project_tools": ({',
            f'    "id": "main", "view": "main", "title": {name!r},',
            '    "subtitle": "Plugin view", "icon_text": "◇",',
            f'    "i18n": {{"en": {{"title": {name!r}, "subtitle": "Plugin view"}}, "zh": {{"title": {name!r}, "subtitle": "插件视图"}}}},',
            "},),",
        ])
        contrib_items.append(
            "ExtensionContribution(WORKBENCH_SURFACE, WorkbenchSurfaceContribution(\n"
            f"        id=\"main\",\n"
            f"        title={name!r},\n"
            "        renderer=WorkbenchSurfaceRenderer(\"plugin_view\", \"main\"),\n"
            "        resource_kinds=(\"file\", \"directory\",),\n"
            "        preferred_side=\"right\",\n"
            "    ))"
        )
    if include_settings:
        plugin_imports.extend([
            "WORKBENCH_SETTINGS_PAGE",
            "WorkbenchSettingsPageContribution",
        ])
        settings_en = f"{name} Settings"
        settings_zh = f"{name} 设置"
        contrib_items.append(
            "ExtensionContribution(WORKBENCH_SETTINGS_PAGE, WorkbenchSettingsPageContribution(\n"
            "        id=\"preferences\",\n"
            f"        title={settings_en!r},\n"
            f"        description={description!r},\n"
            "        icon_name=\"settings\",\n"
            "        order=50,\n"
            f"        i18n={{\"en\": {{\"title\": {settings_en!r}}}, \"zh\": {{\"title\": {settings_zh!r}}}}},\n"
            "    ))"
        )
    return plugin_imports, contrib_items


def _initializer_source(
    pack_id: str,
    name: str,
    description: str,
    *,
    include_tool: bool,
    include_model: bool,
    include_context: bool,
    include_application: bool,
    include_ui: bool,
    include_settings: bool = False,
) -> str:
    imports = ["from cyrene.core.plugin import PluginPack"]
    plugin_names: list[str] = []
    exports = ["plugin_pack"]
    if include_tool:
        imports.append("from .tool import TOOL_PLUGIN")
        plugin_names.append("TOOL_PLUGIN")
        exports.append("TOOL_PLUGIN")
    if include_model:
        imports.append("from .model import MODEL_PLUGIN")
        plugin_names.append("MODEL_PLUGIN")
        exports.append("MODEL_PLUGIN")
    if include_context:
        imports.append("from .context import setup_context")
        exports.append("setup_context")
    if include_application:
        imports.append("from .application import setup_application")
        exports.append("setup_application")
    metadata_lines = [
        '"i18n": {',
        f'    "en": {{"name": {name!r}, "description": {description!r}}},',
        f'    "zh": {{"name": {name!r}, "description": {description!r}}},',
        "},",
    ]
    plugin_imports, contrib_items = _ui_contributions(name, description, metadata_lines, include_ui, include_settings)
    if contrib_items:
        imports[0] = "from cyrene.core.plugin import ExtensionContribution, PluginPack"
        imports.append(f"from cyrene.plugins import {', '.join(plugin_imports)}")
    setup = "setup_context" if include_context else "None"
    application_setup = "setup_application" if include_application else "None"
    plugins = ", ".join(plugin_names)
    if len(plugin_names) == 1:
        plugins += ","
    if contrib_items:
        joined = ",\n    ".join(contrib_items)
        contributions = f"({joined},)"
    else:
        contributions = "()"
    return f'''"""PluginPack generated by Cyrene."""

{chr(10).join(imports)}


plugin_pack = PluginPack(
    id={pack_id!r},
    description={description!r},
    plugins=({plugins}),
    setup={setup},
    application_setup={application_setup},
    contributions={contributions},
    metadata={{
        {chr(10).join(metadata_lines).replace(chr(10), chr(10) + "        ")}
    }},
)

__all__ = {exports!r}
'''


def _application_source(pack_id: str, *, include_ui: bool, include_settings: bool = False) -> str:
    frontend_registration = (
        '    context.provide_frontend_method("ping", ping)\n'
        if include_ui
        else ""
    )
    settings_imports = ""
    settings_block = ""
    if include_settings:
        setting_key = f"{pack_id.replace('-', '_')}_enabled_feature"
        settings_imports = (
            "\nfrom cyrene.platform import settings_store\n"
            "from cyrene.platform.settings_service import PluginSettingsContribution, plugin_setting_spec\n"
            f"\nSETTINGS_TAB_ID = {f'plugin:{pack_id}/preferences'!r}\n"
            f"SETTING_ENABLED = {setting_key!r}\n"
        )
        settings_block = (
            f"    context.provide(\n"
            f"        {f'{pack_id}.settings'!r},\n"
            f"        PluginSettingsContribution(\n"
            f"            specs=(\n"
            f"                plugin_setting_spec(\n"
            f"                    SETTING_ENABLED,\n"
            f"                    \"boolean\",\n"
            f"                    True,\n"
            f"                    namespace=\"runtime\",\n"
            f"                    tab=SETTINGS_TAB_ID,\n"
            f"                    ui={{\"label\": \"Enable feature\", \"i18n\": {{\"zh\": {{\"label\": \"启用功能\"}}}}}},\n"
            f"                ),\n"
            f"            ),\n"
            f"        ),\n"
            f"    )\n\n"
            f"    async def get_config(_args, _request_context):\n"
            f"        return {{\"enabled\": bool(settings_store.get(SETTING_ENABLED, True))}}\n\n"
            f"    context.provide_frontend_method(\"get_config\", get_config)\n"
        )
    return f'''"""Application contribution for the PluginPack."""

from cyrene.plugins.context import PluginApplicationContext{settings_imports}


async def ping(arguments, request_context):
    return {{"ok": True, "echo": arguments, "project_id": request_context["project_id"]}}


async def startup() -> None:
    pass


async def shutdown() -> None:
    pass


def setup_application(context: PluginApplicationContext) -> None:
    # Keep setup synchronous; register async initialization with on_startup.
{settings_block}    @context.router.get({f'/{pack_id}/status'!r})
    async def status():
        return {{"ok": True}}

    context.provide({f'{pack_id}.starter_service'!r}, {{"ready": True}})
    context.on_startup(startup)
    context.on_shutdown(shutdown)
{frontend_registration.rstrip()}
'''


def _ui_source(name: str) -> str:
    title = html.escape(name, quote=True)
    return f'''<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>{title}</title>
  <style>
    :root {{ color-scheme: light dark; font-family: system-ui,sans-serif; }}
    body {{ margin:0; padding:24px; color:CanvasText; background:transparent; }}
    main {{ padding:20px; border:1px solid color-mix(in srgb,CanvasText 16%,transparent); border-radius:16px; }}
    button {{ font:inherit; padding:8px 14px; }} pre {{ white-space:pre-wrap; }}
  </style>
</head>
<body>
  <main><h1>{title}</h1><label>Message <input id="message"></label> <button id="ping">Test backend</button><pre id="output">Ready</pre></main>
  <script>
    const input = document.querySelector('#message');
    input.addEventListener('input', () => {{
      parent.postMessage({{source:'cyrene-plugin',type:'state',state:{{message:input.value}}}}, '*');
    }});
    const pending = new Map();
    function call(method,args) {{
      const requestId = crypto.randomUUID();
      parent.postMessage({{source:'cyrene-plugin',type:'call',requestId,method,args}}, '*');
      return new Promise((resolve,reject) => pending.set(requestId,{{resolve,reject}}));
    }}
    addEventListener('message', event => {{
      const message = event.data || {{}};
      if (event.source !== parent || message.source !== 'cyrene-host') return;
      if (message.type === 'init') {{
        window.pluginContext = message.context;
        input.value = message.context.state?.message ?? '';
        return;
      }}
      if (message.type !== 'response') return;
      const request = pending.get(message.requestId); if (!request) return;
      pending.delete(message.requestId);
      message.ok ? request.resolve(message.result) : request.reject(new Error(message.error));
    }});
    document.querySelector('#ping').addEventListener('click', async () => {{
      try {{ document.querySelector('#output').textContent = JSON.stringify(await call('ping',{{from:'ui',message:input.value}}),null,2); }}
      catch (error) {{ document.querySelector('#output').textContent = String(error); }}
    }});
  </script>
</body>
</html>
'''


async def authoring_guide(arguments: dict[str, Any], _context: PluginContext) -> str:
    lang = "zh" if plugin_language(_context) == "zh" else "en"
    raw_topics = (arguments or {}).get("topics")
    if isinstance(raw_topics, list) and raw_topics:
        guides: dict[str, str] = {}
        unknown: list[str] = []
        ordered: list[str] = []
        for item in raw_topics:
            key = str(item or "").strip().lower()
            if not key or key in guides:
                continue
            if key in {"overview", "all"}:
                guides["overview"] = AUTHORING_GUIDE_ZH if lang == "zh" else AUTHORING_GUIDE
                ordered.append("overview")
            else:
                detail = get_topic_guide(key, lang)
                if detail is None:
                    unknown.append(key)
                else:
                    guides[key] = detail
                    ordered.append(key)
        if unknown:
            return _json({
                "ok": False,
                "error": plugin_localized(
                    _context,
                    "Unknown topics: {topics}. Available: {avail}",
                    "未知专题：{topics}。可选值：{avail}",
                    topics=", ".join(unknown),
                    avail=", ".join(GUIDE_TOPICS),
                ),
                "available_topics": list(GUIDE_TOPICS),
            })
        return _json({
            "ok": True,
            "protocol": "PluginPack",
            "topics": ordered,
            "available_topics": list(GUIDE_TOPICS),
            "guides": guides,
        })
    topic = str((arguments or {}).get("topic") or "overview").strip().lower()
    if topic and topic not in {"overview", "all"}:
        detail = get_topic_guide(topic, lang)
        if detail is None:
            return _json({
                "ok": False,
                "error": plugin_localized(
                    _context,
                    "Unknown topic: {topic}. Available: {topics}",
                    "未知专题：{topic}。可选值：{topics}",
                    topic=topic,
                    topics=", ".join(GUIDE_TOPICS),
                ),
                "available_topics": list(GUIDE_TOPICS),
            })
        return _json({
            "ok": True,
            "protocol": "PluginPack",
            "topic": topic,
            "available_topics": list(GUIDE_TOPICS),
            "guide": detail,
        })
    return _json({
        "ok": True,
        "protocol": "PluginPack",
        "topic": "overview",
        "available_topics": list(GUIDE_TOPICS),
        "guide": AUTHORING_GUIDE_ZH if lang == "zh" else AUTHORING_GUIDE,
    })


def _write_pack_scaffold(
    root: Path,
    files: dict[str, str],
    plugin_type: str,
    context: PluginContext,
) -> str:
    root.mkdir(parents=True, exist_ok=True)
    for relative, content in files.items():
        destination = root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(content, encoding="utf-8")
    validation = _localized_validation(validate_pack_directory(root), context)
    return _json({
        "ok": validation["ok"], "plugin_type": plugin_type,
        "path": str(root), "files": list(files), "validation": validation,
    })


def _scaffold_option_error(plugin_type: str, arguments: dict[str, Any], context: PluginContext) -> str | None:
    inline_view = arguments.get("chat_inline_view") is True
    if inline_view and plugin_type not in {"ui_plugin", "full_pack"}:
        return _json({"ok": False, "error": plugin_localized(
            context, "chat_inline_view requires ui_plugin or full_pack.",
            "chat_inline_view 仅适用于 ui_plugin 或 full_pack。",
        )})
    ui_slots = arguments.get("ui_slots")
    if ui_slots is not None and plugin_type != "overlay_widget":
        return _json({"ok": False, "error": plugin_localized(
            context, "ui_slots requires plugin_type='overlay_widget'.",
            "ui_slots 仅适用于 plugin_type='overlay_widget'。",
        )})
    include_settings = arguments.get("include_settings") is True
    if include_settings and plugin_type not in {"overlay_widget", "application_plugin", "ui_plugin", "full_pack", "workbench_page"}:
        return _json({"ok": False, "error": plugin_localized(
            context, "include_settings requires an application-capable pack type.",
            "include_settings 仅适用于带应用后端的插件包类型。",
        )})
    return None


async def scaffold(arguments: dict[str, Any], context: PluginContext) -> str:
    target = resolve_workspace_path(str(arguments.get("path") or ""), context)
    plugin_type = str(arguments.get("plugin_type") or "").strip()
    if plugin_type not in SCAFFOLD_TYPES:
        return _json({"ok": False, "error": plugin_localized(
            context,
            "plugin_type must be one of: {values}",
            "plugin_type 必须是以下值之一：{values}",
            values=", ".join(SCAFFOLD_TYPES),
        )})
    option_error = _scaffold_option_error(plugin_type, arguments, context)
    if option_error:
        return option_error
    pack_id = str(arguments.get("pack_id") or "").strip()
    name = str(arguments.get("name") or pack_id).strip()
    description = str(arguments.get("description") or name).strip()
    if not pack_id or not name:
        return _json({"ok": False, "error": plugin_localized(
            context,
            "pack_id and name are required.",
            "必须提供 pack_id 和 name。",
        )})
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", pack_id):
        return _json({"ok": False, "error": plugin_localized(
            context,
            "pack_id contains unsupported characters.",
            "pack_id 包含不支持的字符。",
        )})
    tool_name = str(arguments.get("plugin_name") or _component_identifier(pack_id, "Tool")).strip()
    model_name = str(arguments.get("model_plugin_name") or _component_identifier(pack_id, "Model")).strip()
    provider_id = str(arguments.get("provider_id") or pack_id).strip().lower()
    for label, value in (("plugin_name", tool_name), ("model_plugin_name", model_name)):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", value):
            return _json({"ok": False, "error": plugin_localized(
                context,
                "{label} contains unsupported characters.",
                "{label} 包含不支持的字符。",
                label=label,
            )})
    if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,127}", provider_id):
        return _json({"ok": False, "error": plugin_localized(
            context,
            "provider_id contains unsupported characters.",
            "provider_id 包含不支持的字符。",
        )})

    if plugin_type == "standalone_tool":
        if target.suffix != ".py":
            return _json({"ok": False, "error": plugin_localized(
                context,
                "A standalone_tool path must end in .py.",
                "standalone_tool 路径必须以 .py 结尾。",
            )})
        if target.exists():
            return _json({"ok": False, "error": plugin_localized(context, "The scaffold target must be new.", "脚手架目标必须是新文件。")})
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(_tool_source(tool_name, name, description, standalone=True), encoding="utf-8")
        validation = _localized_validation(validate_standalone_plugin(target), context)
        return _json({
            "ok": validation["ok"], "plugin_type": plugin_type,
            "path": str(target), "files": [target.name], "validation": validation,
        })

    root = target
    if root.exists() and (not root.is_dir() or any(root.iterdir())):
        return _json({"ok": False, "error": plugin_localized(context, "The scaffold target must be new or empty.", "脚手架目标必须是新目录或空目录。")})
    return _scaffold_pack(root, plugin_type, pack_id, name, description, tool_name, model_name, provider_id, arguments, context)


def _scaffold_pack(
    root: Path, plugin_type: str, pack_id: str, name: str, description: str,
    tool_name: str, model_name: str, provider_id: str, arguments: dict[str, Any], context: PluginContext,
) -> str:
    inline_view = arguments.get("chat_inline_view") is True
    include_settings = arguments.get("include_settings") is True
    if plugin_type in EXTRA_SCAFFOLD_TYPES:
        try:
            files = build_extra_scaffold_files(
                plugin_type,
                pack_id,
                name,
                description,
                ui_slots=arguments.get("ui_slots"),
                include_settings=include_settings,
            )
        except ValueError as exc:
            return _json({"ok": False, "error": str(exc)})
        return _write_pack_scaffold(root, files, plugin_type, context)
    flags = {
        "tool_pack": (True, False, False, False, False),
        "model_plugin": (False, True, False, False, False),
        "context_plugin": (False, False, True, False, False),
        "application_plugin": (False, False, False, True, False),
        "ui_plugin": (inline_view, False, False, True, True),
        "full_pack": (True, True, True, True, True),
    }
    include_tool, include_model, include_context, include_application, include_ui = flags[plugin_type]
    files: dict[str, str] = {
        "__init__.py": _initializer_source(
            pack_id, name, description,
            include_tool=include_tool,
            include_model=include_model,
            include_context=include_context,
            include_application=include_application,
            include_ui=include_ui,
            include_settings=include_settings,
        ),
    }
    if include_tool:
        files["tool.py"] = _tool_source(tool_name, name, description, standalone=False, inline_view=inline_view)
    if include_model:
        files["model.py"] = _model_source(model_name, provider_id, name, description)
    if include_context:
        files["context.py"] = _context_source(pack_id, name)
    if include_application:
        files["application.py"] = _application_source(pack_id, include_ui=include_ui, include_settings=include_settings)
    if include_ui:
        files["ui/index.html"] = _ui_source(name)
    return _write_pack_scaffold(root, files, plugin_type, context)


async def validate(arguments: dict[str, Any], context: PluginContext) -> str:
    source = resolve_workspace_path(str(arguments.get("path") or ""), context)
    return _json(_localized_validation(validate_plugin_source(source), context))


def _pack_status(host: Any, pack_id: str) -> dict[str, Any]:
    pack = next(p for p in host.registry.list_packs() if p.id == pack_id)
    return pack_status(host.registry, pack, host)


def _plugin_status(host: Any, registered: Any) -> dict[str, Any]:
    return plugin_status(host.registry, registered, host)


def _failed_sources(host: Any) -> list[dict[str, Any]]:
    """Only expose failed top-level plugin entries as deletion targets."""
    root = Path(host.plugin_directory).resolve()
    entries = []
    for failure in getattr(host, "load_failures", ()):
        path = Path(failure.path).resolve()
        if (path.parent != root or path.name.startswith((".", "_"))
                or not (path.is_dir() or (path.is_file() and path.suffix == ".py"))):
            continue
        entries.append({"kind": "source", "id": path.name, "source": str(path),
                        "loaded": False, "error": failure.error})
    return entries


_INSPECT_SUMMARY_FIELDS = (
    "frontend_methods",
    "frontend_views",
    "topbar_islands",
    "topbar_island_states",
    "workbench_ui_slots",
    "workbench_pages",
    "workbench_themes",
    "workbench_settings_pages",
    "notification_categories",
    "notification_channels",
    "ui_slot_runtime",
)


async def _attach_pack_runtime_inspect(
    host: Any,
    result: dict[str, Any],
    context: PluginContext,
) -> dict[str, Any]:
    """Enrich successful pack install/update results with a live runtime inspect snapshot."""
    if not result.get("ok") or host is None:
        return result
    pack_id = str(result.get("identity") or result.get("id") or "").strip()
    if not pack_id:
        return result
    if not any(p.id == pack_id for p in host.registry.list_packs()):
        return result
    if not callable(getattr(host, "workbench_contributions", None)):
        return result
    from cyrene.plugins.native_runtime import run_context_value
    ui_instance_id = str(run_context_value(context, "ui_instance_id") or "").strip()
    inspected = await inspect_pack_runtime_async(host, pack_id, ui_instance_id=ui_instance_id)
    if not inspected.get("ok"):
        return result
    enriched = dict(result)
    for field in _INSPECT_SUMMARY_FIELDS:
        if field in inspected:
            enriched[field] = inspected[field]
    return enriched


async def install(arguments: dict[str, Any], context: PluginContext) -> str:
    from cyrene.plugins.installation import install_source

    source = resolve_workspace_path(str(arguments.get("path") or ""), context)
    host = application_plugin_scope()
    result = await install_source(host, source)
    result = await apply_install_permissions(
        host, source, result, grant_permissions=arguments.get("grant_permissions", True) is not False,
    )
    if result.get("ok") and result.get("source_type") == "pack":
        result = await _attach_pack_runtime_inspect(host, result, context)
    result = _localized_validation(result, context)
    messages = {
        "The Plugin application host is unavailable.": "Plugin 应用宿主当前不可用。",
        "Plugin source already exists; edit or delete it instead.": "插件源码已存在；请改用编辑或删除。",
    }
    if result.get("error") in messages:
        result["error"] = plugin_localized(context, result["error"], messages[result["error"]])
    return _json(result)


async def update_plugin(arguments: dict[str, Any], context: PluginContext) -> str:
    from zipfile import BadZipFile
    from cyrene.plugins.update import update_source

    try:
        source = resolve_workspace_path(str(arguments.get("path") or ""), context)
        host = application_plugin_scope()
        pack_id = str(arguments.get("id") or "")
        result = await update_source(host, source, pack_id)
        result = append_update_permission_status(host, result)
        if result.get("ok"):
            result = await _attach_pack_runtime_inspect(host, result, context)
    except (ValueError, OSError, BadZipFile) as exc:
        result = {"ok": False, "error": str(exc)}
    return _json(_localized_validation(result, context))


async def reload_plugins(_arguments: dict[str, Any], _context: PluginContext) -> str:
    host = application_plugin_scope()
    if host is None:
        return _json({"ok": False, "error": plugin_localized(
            _context,
            "The Plugin application host is unavailable.",
            "Plugin 应用宿主当前不可用。",
        )})
    _seed, failures = await host.reload_user_plugins()
    return _json({
        "ok": not failures,
        "failures": [{
            "path": str(item.path),
            "error": plugin_localized(
                _context,
                "Plugin source failed to load: {detail}",
                "Plugin 源码加载失败：{detail}",
                detail=item.error,
            ),
        } for item in failures],
        "restart_required_packs": list(host.restart_required_packs),
    })


def _manage_list_payload(host: Any, registry: Any) -> dict[str, Any]:
    packs = [{
        "kind": "pack",
        "id": pack.id,
        "description": pack.description,
        **_pack_status(host, pack.id),
        "locked": registry.pack_locked(pack.id),
        "source": registry.pack_source(pack.id),
        "plugins": [plugin.canonical_name for plugin in pack.plugins],
    } for pack in registry.list_packs()]
    plugins = [{
        "kind": "plugin",
        "id": item.plugin.canonical_name,
        "name": item.plugin.name,
        "plugin_kind": item.plugin.kind,
        "pack_id": item.pack_id or "",
        **_plugin_status(host, item),
        "locked": registry.plugin_locked(item.plugin.name),
        "source": item.source,
    } for item in registry.list_plugins()]
    return {
        "ok": True,
        "packs": packs,
        "plugins": plugins,
        "failed_sources": _failed_sources(host),
        "load_failures": [{"path": str(item.path), "error": item.error}
                          for item in getattr(host, "load_failures", ())],
    }


async def manage_plugins(arguments: dict[str, Any], context: PluginContext) -> str:
    """Manage the installed state without introducing update/rollback semantics."""

    host = application_plugin_scope()
    if host is None:
        return _json({"ok": False, "error": plugin_localized(
            context, "Plugin application host is unavailable.", "插件应用宿主当前不可用。"
        )})
    action = str(arguments.get("action") or "list").strip().lower()
    kind = str(arguments.get("kind") or "").strip().lower()
    identity = str(arguments.get("id") or "").strip()
    registry = host.registry
    runtime_reply = await dispatch_runtime_manage_action(action, host, arguments, context=context)
    if runtime_reply is not None:
        return _json(runtime_reply)
    if action == "list":
        return _json(_manage_list_payload(host, registry))
    if action not in {"enable", "disable", "delete"}:
        return _json({"ok": False, "error": "action must be list, inspect, call_rpc, enable, disable, or delete"})
    if kind not in {"pack", "plugin", "source"} or not identity:
        return _json({"ok": False, "error": "kind and id are required"})
    if action in {"enable", "disable"}:
        if kind == "source":
            return _json({"ok": False, "error": "Repair failed source with PluginSourceManager, then PluginReload before enabling it."})
        enabled = action == "enable"
        try:
            if kind == "pack":
                plugin_updates, pack_updates = {}, {identity: enabled}
            else:
                match = next(
                    (
                        item for item in registry.list_plugins()
                        if item.plugin.canonical_name == identity or item.plugin.name == identity
                    ),
                    None,
                )
                if match is None:
                    raise ValueError("Plugin not found")
                plugin_updates, pack_updates = {match.plugin.name: enabled}, {}
            await update_activation(registry, host, plugins=plugin_updates,
                                    packs=pack_updates, actor="agent")
        except Exception as exc:
            return _json({"ok": False, "error": str(exc)})
        return _json({"ok": True, "action": action, "kind": kind, "id": identity,
                      **(_pack_status(host, identity) if kind == "pack" else _plugin_status(host, match))})

    plugin_root = Path(host.plugin_directory).resolve()
    if kind == "source":
        failed = next((item for item in _failed_sources(host) if item["id"] == identity), None)
        if failed is None:
            return _json({"ok": False, "error": "Not a failed installed source; use an id from PluginManager.failed_sources."})
        source_path = Path(failed["source"])
    elif kind == "pack":
        try:
            source = registry.pack_source(identity)
        except Exception as exc:
            return _json({"ok": False, "error": str(exc)})
        source_path = Path(source).resolve() if source != "core" else Path()
        if source == "core" or source_path.parent != plugin_root:
            return _json({"ok": False, "error": "PluginPack is not a managed installed pack"})
    else:
        match = next(
            (
                item for item in registry.list_plugins()
                if item.plugin.canonical_name == identity or item.plugin.name == identity
            ),
            None,
        )
        if match is None:
            return _json({"ok": False, "error": "Plugin not found"})
        if match.pack_id is not None:
            return _json({
                "ok": False,
                "error": "This Plugin belongs to a PluginPack; delete the pack instead.",
                "pack_id": match.pack_id,
            })
        source_path = Path(match.source).resolve() if match.source != "core" else Path()
        if match.source == "core" or source_path.parent != plugin_root:
            return _json({"ok": False, "error": "Plugin is not a managed installed Plugin"})
    try:
        _seed, failures = await delete_source(host, source_path)
    except Exception as exc:
        return _json({"ok": False, "error": str(exc)})
    return _json({
        "ok": not source_path.exists(),
        "action": "delete",
        "kind": kind,
        "id": identity,
        "restart_required": source_path.name in host.restart_required_packs,
        "other_failures": [{"path": str(item.path), "error": item.error} for item in failures],
    })


_EDITABLE_SUFFIXES = frozenset({
    ".py", ".json", ".html", ".css", ".js", ".jsx", ".mjs", ".md", ".txt", ".svg",
})
_SYSTEM_HOOK_CONFIRMATION_TTL_SECONDS = 600
_PENDING_SYSTEM_HOOK_CONFIRMATIONS: dict[str, tuple[str, float]] = {}


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _stable_digest(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
        default=str,
    ).encode("utf-8")
    return _sha256(encoded)


def _issue_system_hook_confirmation(value: Any) -> str:
    now = time.monotonic()
    for token, (_digest, expires_at) in tuple(
        _PENDING_SYSTEM_HOOK_CONFIRMATIONS.items()
    ):
        if expires_at <= now:
            _PENDING_SYSTEM_HOOK_CONFIRMATIONS.pop(token, None)
    token = secrets.token_urlsafe(24)
    _PENDING_SYSTEM_HOOK_CONFIRMATIONS[token] = (
        _stable_digest(value),
        now + _SYSTEM_HOOK_CONFIRMATION_TTL_SECONDS,
    )
    return token


def _consume_system_hook_confirmation(token: Any, value: Any) -> bool:
    normalized = str(token or "").strip()
    pending = _PENDING_SYSTEM_HOOK_CONFIRMATIONS.pop(normalized, None)
    if pending is None:
        return False
    digest, expires_at = pending
    return expires_at > time.monotonic() and secrets.compare_digest(
        digest,
        _stable_digest(value),
    )


def _core_source_root() -> Path:
    from cyrene.core.plugin import core_impl

    source = Path(getattr(core_impl, "__file__", None) or "").resolve()
    if not source.is_file() or source.suffix != ".py":
        raise RuntimeError("Editable core Plugin sources are unavailable in this installation")
    return source.parent


def _source_target(raw_path: Any) -> tuple[Path, Path, str, bool]:
    value = str(raw_path or "").strip().replace("\\", "/")
    if not value:
        raise ValueError("path is required")
    host = application_plugin_scope()
    if host is None:
        raise RuntimeError("Plugin application host is unavailable")
    is_core = value.startswith("@core/")
    if is_core:
        root = _core_source_root()
        relative = value.removeprefix("@core/")
        system = True
    else:
        root = Path(host.plugin_directory).resolve()
        relative = value
        manifest = root / ".upstream-hashes.json"
        try:
            payload = json.loads(manifest.read_text(encoding="utf-8"))
            seeded = payload.get("files") if isinstance(payload, dict) else {}
        except (OSError, UnicodeError, json.JSONDecodeError):
            seeded = {}
        parts = Path(relative).parts
        top = parts[0] if parts else ""
        system = isinstance(seeded, dict) and any(
            str(item).replace("\\", "/").split("/", 1)[0] == top
            for item in seeded
        )
    target = (root / relative).resolve()
    if target == root or root not in target.parents:
        raise ValueError("path must stay inside the selected Plugin source root")
    if target.suffix.lower() not in _EDITABLE_SUFFIXES:
        raise ValueError("file type is not editable through PluginSourceManager")
    relative_public = target.relative_to(root).as_posix()
    return root, target, f"@core/{relative_public}" if is_core else relative_public, system


def _confirmation_required(
    context: PluginContext,
    *,
    target: str,
    kind: str,
    preview: Any = None,
    confirmation_token: str = "",
) -> str:
    return _json({
        "ok": False,
        "code": "user_confirmation_required",
        "requires_user_review": True,
        "target": target,
        "target_kind": kind,
        "preview": preview,
        "confirmation_token": confirmation_token,
        "error": plugin_localized(
            context,
            "This system-level change requires the user to review the exact diff and confirm it.",
            "这是系统级修改，必须先由用户审核具体差异并明确确认。",
        ),
    })


async def manage_plugin_source(arguments: dict[str, Any], context: PluginContext) -> str:
    """Read or precisely mutate editable Plugin source under central review."""

    action = str(arguments.get("action") or "list").strip().lower()
    host = application_plugin_scope()
    if host is None:
        return _json({"ok": False, "error": plugin_localized(
            context, "Plugin application host is unavailable.", "Plugin 应用宿主当前不可用。"
        )})
    if action == "list":
        user_root = Path(host.plugin_directory).resolve()
        try:
            core_root = _core_source_root()
        except RuntimeError:
            core_root = None
        items: list[dict[str, Any]] = []
        for root, prefix in ((user_root, ""), (core_root, "@core/")):
            if root is None or not root.is_dir():
                continue
            for candidate in sorted(root.rglob("*")):
                if len(items) >= 1000:
                    break
                if not candidate.is_file() or candidate.suffix.lower() not in _EDITABLE_SUFFIXES or "__pycache__" in candidate.parts:
                    continue
                _, _, public_path, system = _source_target(prefix + candidate.relative_to(root).as_posix())
                items.append({
                    "path": public_path,
                    "system": system,
                    "size": candidate.stat().st_size,
                    "sha256": _sha256(candidate.read_bytes()),
                })
        return _json({"ok": True, "count": len(items), "items": items})
    try:
        _root, target, public_path, system = _source_target(arguments.get("path"))
    except (TypeError, ValueError, RuntimeError) as exc:
        return _json({"ok": False, "error": str(exc)})
    if action == "read":
        if not target.is_file():
            return _json({"ok": False, "code": "plugin_source_not_found", "path": public_path})
        data = target.read_bytes()
        return _json({
            "ok": True, "path": public_path, "system": system,
            "sha256": _sha256(data), "content": data.decode("utf-8"),
        })
    if action not in {"write", "delete"}:
        return _json({"ok": False, "error": "action must be list, read, write, or delete"})
    existing = target.read_bytes() if target.is_file() else None
    expected = str(arguments.get("expected_sha256") or "").strip()
    if existing is not None and (not expected or expected != _sha256(existing)):
        return _json({
            "ok": False, "code": "source_revision_mismatch", "path": public_path,
            "current_sha256": _sha256(existing),
            "error": plugin_localized(
                context,
                "Read the current file and submit its exact sha256 before modifying it.",
                "修改前必须先读取当前文件，并提交完全匹配的 sha256。",
            ),
        })
    if system and arguments.get("user_confirmed") is not True and not run_has_full_access(run_context_data(context)):
        proposed = "" if action == "delete" else str(arguments.get("content") or "")
        current_text = existing.decode("utf-8", errors="replace") if existing is not None else ""
        diff = "".join(difflib.unified_diff(
            current_text.splitlines(keepends=True),
            proposed.splitlines(keepends=True),
            fromfile=f"a/{public_path}",
            tofile=f"b/{public_path}",
        ))
        return _confirmation_required(
            context,
            target=public_path,
            kind="system_plugin_source",
            preview={
                "action": action,
                "current_sha256": _sha256(existing) if existing is not None else "",
                "proposed_sha256": _sha256(proposed.encode("utf-8")),
                "diff": diff[:20000],
                "diff_truncated": len(diff) > 20000,
            },
        )
    if action == "delete":
        if existing is None:
            return _json({"ok": False, "code": "plugin_source_not_found", "path": public_path})
        target.unlink()
    else:
        content = arguments.get("content")
        if not isinstance(content, str):
            return _json({"ok": False, "error": "content must be a string"})
        if len(content.encode("utf-8")) > 2 * 1024 * 1024:
            return _json({"ok": False, "error": "content exceeds 2 MB"})
        if target.suffix.lower() == ".py":
            try:
                ast.parse(content, filename=str(target))
            except SyntaxError as exc:
                return _json({"ok": False, "code": "python_syntax_invalid", "error": str(exc)})
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    failures: list[dict[str, str]] = []
    restart_required = system and public_path.startswith("@core/")
    if not restart_required:
        _seed, loaded_failures = await host.reload_user_plugins()
        failures = [{"path": str(item.path), "error": item.error} for item in loaded_failures]
        from cyrene.plugins.maintenance import source_health
        restart_required = source_health(host, public_path.split("/", 1)[0])["restart_required"]
    return _json({
        "ok": not failures,
        "action": action,
        "path": public_path,
        "system": system,
        "sha256": _sha256(target.read_bytes()) if target.is_file() else "",
        "restart_required": restart_required,
        "failures": failures,
    })


async def manage_hooks(arguments: dict[str, Any], context: PluginContext) -> str:
    """Manage user Hooks and reviewed system-Hook overrides."""

    from cyrene.plugins.builtin.cyrene_cli.hooks import CliHookService, public_hook
    from cyrene.workbench.core_adapter.hook_listing import runtime_hook_listing, update_runtime_hook

    action = str(arguments.get("action") or "list").strip().lower()
    scope = str(arguments.get("scope") or "user").strip().lower()
    if scope not in {"user", "system", "all"}:
        return _json({"ok": False, "error": "scope must be user, system, or all"})
    host = application_plugin_scope()
    if host is None:
        return _json({"ok": False, "error": "Plugin application host is unavailable"})
    service = context.services.get("cli")
    user_hooks = getattr(service, "hooks", None) or CliHookService()
    if action == "list":
        result: dict[str, Any] = {"ok": True}
        if scope in {"user", "all"}:
            listing = service.hook_listing() if callable(
                getattr(service, "hook_listing", None)
            ) else {}
            result["user_hooks"] = listing.get("hooks") or [
                public_hook(item) for item in user_hooks.list()
            ]
            result["proposals"] = list(listing.get("proposals") or [])
            result["configuration_results"] = dict(
                listing.get("configuration_results") or {}
            )
        if scope in {"system", "all"}:
            result["system_hooks"] = runtime_hook_listing(host.db_path)
        return _json(result)
    mutation = arguments.get("hook", {})
    if not isinstance(mutation, dict):
        return _json({"ok": False, "error": "hook must be an object"})
    hook_id = str(arguments.get("hook_id") or mutation.get("id") or "").strip()
    if scope == "system":
        if action not in {"update", "disable"}:
            return _json({"ok": False, "error": "system Hooks support update or disable"})
        current_event = str(arguments.get("event") or "").strip()
        current_plugin_id = str(arguments.get("plugin_id") or "").strip()
        matches = [
            item for item in runtime_hook_listing(host.db_path)
            if item["id"] == hook_id
            and (not current_event or item["event"] == current_event)
            and (not current_plugin_id or item["plugin_id"] == current_plugin_id)
        ]
        if len(matches) != 1:
            return _json({"ok": False, "code": "system_hook_not_found_or_ambiguous"})
        current = matches[0]
        payload = {
            **dict(mutation),
            "event": current["event"],
            "plugin_id": current["plugin_id"],
            "enabled": False if action == "disable" else mutation.get("enabled", current["enabled"]),
            "acknowledge_risk": True,
        }
        proposed = dict(current)
        for key in (
            "enabled", "root_only", "matcher", "failure_policy", "config",
            "created_at", "action",
        ):
            if key in payload:
                proposed[key] = payload[key]
        proposed["id"] = str(payload.get("new_hook_id", current["id"]))
        proposed["event"] = str(payload.get("new_event", current["event"]))
        proposed["plugin_id"] = str(
            payload.get("new_plugin_id", current["plugin_id"])
        )
        confirmation_value = {
            "target": {
                "id": current["id"],
                "event": current["event"],
                "plugin_id": current["plugin_id"],
            },
            "action": action,
            "current": current,
            "proposed": proposed,
            "payload": payload,
        }
        full_access = run_has_full_access(run_context_data(context))
        if not full_access and arguments.get("user_confirmed") is not True:
            current_text = json.dumps(current, ensure_ascii=False, indent=2, sort_keys=True)
            proposed_text = json.dumps(proposed, ensure_ascii=False, indent=2, sort_keys=True)
            diff = "".join(difflib.unified_diff(
                current_text.splitlines(keepends=True),
                proposed_text.splitlines(keepends=True),
                fromfile="current-system-hook.json",
                tofile="proposed-system-hook.json",
            ))
            token = _issue_system_hook_confirmation(confirmation_value)
            return _confirmation_required(
                context,
                target=hook_id,
                kind="system_hook",
                preview={
                    "action": action,
                    "current": current,
                    "proposed": proposed,
                    "diff": diff,
                },
                confirmation_token=token,
            )
        if not full_access and not _consume_system_hook_confirmation(
            arguments.get("confirmation_token"),
            confirmation_value,
        ):
            return _json({
                "ok": False,
                "code": "system_hook_confirmation_invalid",
                "error": plugin_localized(
                    context,
                    "The confirmation is missing, expired, or does not match this exact change.",
                    "确认令牌缺失、已过期，或与本次具体修改不一致。",
                ),
            })
        return _json(update_runtime_hook(host.db_path, hook_id, payload))
    if scope != "user":
        return _json({"ok": False, "error": "mutations require scope=user or scope=system"})
    if action in {"approve_proposal", "reject_proposal"}:
        if not callable(getattr(service, "decide_hook_proposal", None)):
            return _json({"ok": False, "error": "CLI Hook proposal service is unavailable"})
        proposal_id = str(arguments.get("proposal_id") or "").strip()
        if not proposal_id:
            return _json({"ok": False, "error": "proposal_id is required"})
        return _json(service.decide_hook_proposal(
            proposal_id,
            action == "approve_proposal",
        ))
    if action == "generate":
        if not callable(getattr(service, "request_hook_generation", None)):
            return _json({"ok": False, "error": "Hook generation service is unavailable"})
        return _json(service.request_hook_generation(mutation))
    if action == "regenerate":
        if not hook_id or not callable(getattr(service, "retry_hook_generation", None)):
            return _json({"ok": False, "error": "Hook regeneration service is unavailable"})
        return _json(service.retry_hook_generation(hook_id, mutation))
    if action == "create":
        if not mutation:
            return _json({"ok": False, "error": "hook is required for create"})
        if callable(getattr(service, "save_hook", None)):
            return _json(service.save_hook(mutation))
        return _json({"ok": True, "hook": public_hook(user_hooks.save(mutation, actor="agent"))})
    if action == "update":
        if not mutation:
            return _json({"ok": False, "error": "hook is required for update"})
        if not hook_id or user_hooks.get(hook_id) is None:
            return _json({"ok": False, "code": "user_hook_not_found"})
        existing = user_hooks.get(hook_id) or {}
        if existing.get("configured_by_agent") is True and (
            set(mutation) - {"timeout_seconds", "priority"}
        ):
            unsupported = set(mutation) - {
                "name", "event", "action_instruction", "description",
                "timeout_seconds", "priority",
            }
            if unsupported:
                return _json({
                    "ok": False,
                    "error": "Agent-generated Hooks must change behavior through action_instruction",
                    "unsupported": sorted(unsupported),
                })
            if not callable(getattr(service, "retry_hook_generation", None)):
                return _json({"ok": False, "error": "Hook regeneration service is unavailable"})
            return _json(service.retry_hook_generation(hook_id, mutation))
        if callable(getattr(service, "save_hook", None)):
            return _json(service.save_hook(mutation, hook_id=hook_id))
        return _json({"ok": True, "hook": public_hook(user_hooks.save({**mutation, "id": hook_id}, actor="agent"))})
    if action in {"enable", "disable"}:
        if not hook_id or user_hooks.get(hook_id) is None:
            return _json({"ok": False, "code": "user_hook_not_found"})
        enabled = action == "enable"
        if callable(getattr(service, "set_hook_enabled", None)):
            return _json(service.set_hook_enabled(hook_id, enabled))
        return _json({"ok": True, "hook": public_hook(
            user_hooks.set_enabled(hook_id, enabled, actor="agent")
        )})
    if action == "test":
        if not hook_id or not callable(getattr(service, "test_hook", None)):
            return _json({"ok": False, "error": "Hook test service is unavailable"})
        return _json(await service.test_hook(hook_id, mutation))
    if action == "delete":
        if callable(getattr(service, "delete_hook", None)):
            return _json(service.delete_hook(hook_id))
        return _json({"ok": user_hooks.delete(hook_id, actor="agent")})
    return _json({"ok": False, "error": "unsupported user Hook action"})


__all__ = [
    "AUTHORING_GUIDE",
    "AUTHORING_GUIDE_ZH",
    "SCAFFOLD_TYPES",
    "authoring_guide",
    "install",
    "manage_hooks",
    "manage_plugins",
    "manage_plugin_source",
    "reload_plugins",
    "scaffold",
    "validate",
    "validate_pack_directory",
    "validate_plugin_source",
    "validate_standalone_plugin",
]
