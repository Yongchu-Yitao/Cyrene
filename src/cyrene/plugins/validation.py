"""Static validation of editable plugin sources; does not import plugin code."""
from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

from cyrene.core.plugin.extensions import SETUP_SYNC_ERROR
from cyrene.plugins.slot_validation import validate_slot_module

LEGACY_PROTOCOL_ERROR = "Legacy plugin.json protocol is unsupported; migrate to Plugin / PluginPack using PluginAuthoringGuide."

def _find_pack_call(tree: ast.AST) -> ast.Call | None:
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        function = node.func
        if isinstance(function, ast.Name) and function.id == "PluginPack":
            return node
        if isinstance(function, ast.Attribute) and function.attr == "PluginPack":
            return node
    return None


def _constructor_name(call: ast.Call) -> str:
    function = call.func
    if isinstance(function, ast.Name):
        return function.id
    if isinstance(function, ast.Attribute):
        return function.attr
    return ""


def _assigned_constructor(tree: ast.AST, variable: str, constructor: str) -> ast.Call | None:
    for node in getattr(tree, "body", ()):
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        targets = node.targets if isinstance(node, ast.Assign) else (node.target,)
        if not any(isinstance(target, ast.Name) and target.id == variable for target in targets):
            continue
        value = node.value
        if isinstance(value, ast.Call) and _constructor_name(value) == constructor:
            return value
    return None


def _collect_module_constants(tree: ast.AST | None) -> dict[str, ast.AST]:
    constants: dict[str, ast.AST] = {}
    if tree is None:
        return constants
    for node in getattr(tree, "body", ()):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    constants[target.id] = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            constants[node.target.id] = node.value
    return constants


def _eval_ast_op(
    node: ast.AST,
    constants: dict[str, ast.AST],
    seen: frozenset[str],
) -> Any:
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _eval_ast_literal(node.left, constants, seen)
        right = _eval_ast_literal(node.right, constants, seen)
        if (isinstance(left, str) and isinstance(right, str)) or (
            isinstance(left, (int, float)) and isinstance(right, (int, float))
        ):
            return left + right
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        val = _eval_ast_literal(node.operand, constants, seen)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            return +val if isinstance(node.op, ast.UAdd) else -val
    raise ValueError("unsupported AST node")


def _eval_ast_literal(
    node: ast.AST,
    constants: dict[str, ast.AST],
    seen: frozenset[str] = frozenset(),
) -> Any:
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in seen or node.id not in constants:
            raise ValueError(f"unresolved symbol: {node.id}")
        return _eval_ast_literal(constants[node.id], constants, seen | {node.id})
    if isinstance(node, ast.Tuple):
        return tuple(_eval_ast_literal(el, constants, seen) for el in node.elts)
    if isinstance(node, ast.List):
        return [_eval_ast_literal(el, constants, seen) for el in node.elts]
    if isinstance(node, ast.Dict):
        out: dict[Any, Any] = {}
        for k, v in zip(node.keys, node.values):
            if k is None:
                spread = _eval_ast_literal(v, constants, seen)
                if not isinstance(spread, dict):
                    raise ValueError("non-dict spread")
                out.update(spread)
            else:
                out[_eval_ast_literal(k, constants, seen)] = _eval_ast_literal(v, constants, seen)
        return out
    return _eval_ast_op(node, constants, seen)


def _literal_keyword(
    call: ast.Call,
    name: str,
    default: Any = None,
    constants: dict[str, ast.AST] | None = None,
) -> Any:
    consts = constants or {}
    for keyword in call.keywords:
        if keyword.arg == name:
            try:
                return _eval_ast_literal(keyword.value, consts)
            except (ValueError, TypeError):
                return default
    return default


def _plugin_calls(trees: dict[Path, ast.AST]) -> tuple[ast.Call, ...]:
    return tuple(
        node
        for tree in trees.values()
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and _constructor_name(node) == "Plugin"
    )


def validate_standalone_plugin(source: Path) -> dict[str, Any]:
    source = source.resolve()
    errors: list[str] = []
    warnings: list[str] = []
    if not source.is_file() or source.suffix != ".py":
        return {
            "ok": False,
            "installable": False,
            "path": str(source),
            "errors": ["standalone Plugin must be a Python file"],
            "warnings": [],
        }
    try:
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
    except (OSError, UnicodeError, SyntaxError) as exc:
        return {
            "ok": False,
            "installable": False,
            "path": str(source),
            "errors": [str(exc)],
            "warnings": [],
        }
    call = _assigned_constructor(tree, "plugin", "Plugin")
    if call is None:
        errors.append("standalone module must construct Plugin and expose it as plugin")
        plugin_name = source.stem
        plugin_kind = "tool"
    else:
        consts = _collect_module_constants(tree)
        plugin_name = str(_literal_keyword(call, "name", source.stem, consts) or source.stem)
        plugin_kind = str(_literal_keyword(call, "kind", "tool", consts) or "tool")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", plugin_name):
            errors.append(f"Plugin name contains unsupported characters: {plugin_name}")
        if plugin_kind not in {"tool", "model"}:
            errors.append("Plugin kind must be tool or model")
        metadata = _literal_keyword(call, "metadata", None, consts)
        if metadata is None:
            warnings.append("metadata is dynamic; i18n requires runtime validation")
        elif not isinstance(metadata, dict) or not isinstance(metadata.get("i18n", {}), dict):
            errors.append("Plugin metadata.i18n must be an object")
    if source.name.startswith((".", "_")):
        errors.append("standalone Plugin filename cannot start with . or _")
    return {
        "ok": not errors,
        "installable": not errors,
        "path": str(source),
        "source_type": "standalone",
        "plugin_name": plugin_name,
        "plugin_kind": plugin_kind,
        "errors": errors,
        "warnings": warnings,
    }


def _setup_definition(module: Path, expression: ast.AST, trees: dict[Path, ast.AST],
                      seen: frozenset[tuple[Path, str]] = frozenset()) -> ast.AST | None:
    if not isinstance(expression, ast.Name) or module not in trees:
        return None
    name = expression.id
    key = (module, name)
    if key in seen:
        return None
    seen = seen | {key}
    for node in trees[module].body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
        if isinstance(node, ast.ImportFrom) and node.level:
            for alias in node.names:
                if (alias.asname or alias.name) != name:
                    continue
                base = module.parent
                for _ in range(node.level - 1):
                    base = base.parent
                target = base.joinpath(*(node.module or "").split("."))
                target = target.with_suffix(".py") if node.module else target / "__init__.py"
                if target not in trees:
                    target = base.joinpath(*(node.module or "").split(".")) / "__init__.py"
                return _setup_definition(target, ast.Name(id=alias.name), trees, seen)
    return None


def _setup_errors(trees: dict[Path, ast.AST]) -> list[str]:
    errors = []
    for module, tree in trees.items():
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            callbacks = []
            if _constructor_name(node) == "PluginPack":
                callbacks = [kw.value for kw in node.keywords
                             if kw.arg in {"setup", "application_setup"}]
            elif _constructor_name(node) == "ExtensionContribution" and len(node.args) >= 2:
                point = node.args[0]
                if getattr(point, "id", getattr(point, "attr", "")) in {"APPLICATION_SETUP", "SESSION_SETUP"}:
                    callbacks = [node.args[1]]
            for callback in callbacks:
                if isinstance(_setup_definition(module, callback, trees), ast.AsyncFunctionDef):
                    errors.append(SETUP_SYNC_ERROR)
    return list(dict.fromkeys(errors))


def _slot_entry(value: ast.AST, consts: dict[str, ast.AST]) -> str | None:
    if isinstance(value, ast.Name):
        value = consts.get(value.id, value)
    if not isinstance(value, ast.Call) or _constructor_name(value) != "WorkbenchUiSlotContribution":
        return None
    entry = _literal_keyword(value, "entry", None, consts)
    if entry is None and len(value.args) > 1:
        try:
            entry = _eval_ast_literal(value.args[1], consts)
        except (TypeError, ValueError):
            return None
    return entry.replace("\\", "/").strip() if isinstance(entry, str) else None


def _validate_ui_slot_entries(root: Path, trees: dict[Path, ast.AST], warnings: list[str]) -> list[str]:
    entries: set[str] = set()
    for tree in trees.values():
        consts = _collect_module_constants(tree)
        # Ignore constructors used only to validate inputs or generate examples.
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or _constructor_name(node) != "ExtensionContribution":
                continue
            for value in [*node.args, *(kw.value for kw in node.keywords)]:
                entry = _slot_entry(value, consts)
                if entry is not None:
                    entries.add(entry)
    return [err for entry in sorted(entries) if (err := validate_slot_module(root, entry, warnings))]


def validate_pack_directory(root: Path) -> dict[str, Any]:
    root = root.resolve()
    errors: list[str] = []
    warnings: list[str] = []
    initializer = root / "__init__.py"
    if not initializer.is_file():
        return {"ok": False, "path": str(root), "errors": [LEGACY_PROTOCOL_ERROR if (root / "plugin.json").is_file() else "PluginPack directory requires __init__.py"], "warnings": []}
    trees: dict[Path, ast.AST] = {}
    for source in sorted(root.rglob("*.py")):
        if "__pycache__" in source.parts:
            continue
        try:
            trees[source] = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        except (OSError, UnicodeError, SyntaxError) as exc:
            errors.append(f"{source.relative_to(root)}: {exc}")
    errors.extend(_setup_errors(trees))
    errors.extend(_validate_ui_slot_entries(root, trees, warnings))
    tree = trees.get(initializer)
    call = _find_pack_call(tree) if tree is not None else None
    if call is None:
        errors.append("__init__.py must construct PluginPack and expose it as plugin_pack")
        pack_id = root.name
        metadata: Any = {}
    else:
        consts = _collect_module_constants(tree)
        pack_id = str(_literal_keyword(call, "id", root.name, consts) or root.name)
        metadata = _literal_keyword(call, "metadata", None, consts)
        if metadata is None:
            warnings.append("metadata is dynamic; frontend contributions require runtime validation")
            metadata = {}
    assigned_pack = _assigned_constructor(tree, "plugin_pack", "PluginPack") if tree is not None else None
    if assigned_pack is None:
        errors.append("__init__.py must expose the PluginPack as plugin_pack")
    if not pack_id or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", pack_id):
        errors.append("PluginPack id contains unsupported characters")
    views = metadata.get("frontend_views", ()) if isinstance(metadata, dict) else ()
    tools = metadata.get("project_tools", ()) if isinstance(metadata, dict) else ()
    view_ids: set[str] = set()
    if not isinstance(views, (list, tuple)):
        errors.append("metadata.frontend_views must be an array")
        views = ()
    for raw in views:
        if not isinstance(raw, dict):
            errors.append("each frontend view must be an object")
            continue
        view_id = str(raw.get("id") or "")
        entry = str(raw.get("entry") or "").replace("\\", "/")
        if not view_id or view_id in view_ids:
            errors.append(f"invalid or duplicate frontend view id: {view_id}")
        view_ids.add(view_id)
        candidate = (root / entry).resolve()
        if not entry or (candidate != root and root not in candidate.parents) or not candidate.is_file():
            errors.append(f"frontend view entry does not exist inside the pack: {entry}")
        if not isinstance(raw.get("i18n", {}), dict):
            errors.append(f"frontend view {view_id} i18n must be an object")
        net_origins = raw.get("network_origins")
        if net_origins is not None:
            if not isinstance(net_origins, (list, tuple)):
                errors.append(f"frontend view {view_id} network_origins must be an array")
            else:
                from cyrene.plugins.ui_contributions import validate_network_origin

                for origin in net_origins:
                    try:
                        validate_network_origin(origin)
                    except ValueError as exc:
                        errors.append(f"frontend view {view_id}: {exc}")
        host_caps = raw.get("host_capabilities")
        if host_caps is not None:
            if not isinstance(host_caps, (list, tuple)):
                errors.append(f"frontend view {view_id} host_capabilities must be an array")
            else:
                from cyrene.plugins.contributions import _PLUGIN_HOST_CAPABILITIES

                for cap in host_caps:
                    if str(cap or "").strip() not in _PLUGIN_HOST_CAPABILITIES:
                        errors.append(f"frontend view {view_id} unsupported host capability: {cap}")
    if not isinstance(tools, (list, tuple)):
        errors.append("metadata.project_tools must be an array")
        tools = ()
    tool_ids: set[str] = set()
    for raw in tools:
        if not isinstance(raw, dict):
            errors.append("each project tool must be an object")
            continue
        tool_id = str(raw.get("id") or "")
        view_id = str(raw.get("view") or "")
        if not tool_id or tool_id in tool_ids:
            errors.append(f"invalid or duplicate project tool id: {tool_id}")
        tool_ids.add(tool_id)
        if view_id not in view_ids:
            errors.append(f"project tool {tool_id} references missing view: {view_id}")
        icon_asset = str(raw.get("icon_asset") or "").replace("\\", "/").strip()
        if icon_asset:
            icon_candidate = (root / icon_asset).resolve()
            if (
                Path(icon_asset).is_absolute()
                or ".." in Path(icon_asset).parts
                or (icon_candidate != root and root not in icon_candidate.parents)
                or not icon_candidate.is_file()
                or icon_candidate.suffix.lower() not in {".svg", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".ico"}
            ):
                errors.append(f"project tool {tool_id} icon_asset does not exist inside the pack: {icon_asset}")
        if not isinstance(raw.get("i18n", {}), dict):
            errors.append(f"project tool {tool_id} i18n must be an object")
    islands = metadata.get("topbar_islands", ()) if isinstance(metadata, dict) else ()
    if not isinstance(islands, (list, tuple)):
        errors.append("metadata.topbar_islands must be an array")
        islands = ()
    island_ids: set[str] = set()
    for raw in islands:
        if not isinstance(raw, dict):
            errors.append("each topbar island must be an object")
            continue
        island_id = str(raw.get("id") or "")
        if not island_id or island_id in island_ids:
            errors.append(f"invalid or duplicate topbar island id: {island_id}")
        island_ids.add(island_id)
        if str(raw.get("width") or "dot") not in {"dot", "full"}:
            errors.append(f"topbar island {island_id} width must be dot or full")
        if str(raw.get("compact_fallback") or "dot") not in {"dot", "menu"}:
            errors.append(f"topbar island {island_id} compact_fallback must be dot or menu")
        if str(raw.get("mode") or "ephemeral") not in {"ephemeral", "ambient", "transient", "persistent"}:
            errors.append(f"topbar island {island_id} mode must be ephemeral, ambient, transient, or persistent")
        popover = raw.get("popover")
        if isinstance(popover, dict):
            pop_view = str(popover.get("view") or "")
            if pop_view and pop_view not in view_ids:
                errors.append(f"topbar island {island_id} references missing view: {pop_view}")
        icon_asset = str(raw.get("icon_asset") or "").replace("\\", "/").strip()
        if icon_asset:
            icon_candidate = (root / icon_asset).resolve()
            if (
                Path(icon_asset).is_absolute()
                or ".." in Path(icon_asset).parts
                or (icon_candidate != root and root not in icon_candidate.parents)
                or not icon_candidate.is_file()
                or icon_candidate.suffix.lower() not in {".svg", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".ico"}
            ):
                errors.append(f"topbar island {island_id} icon_asset does not exist inside the pack: {icon_asset}")
        show_icon = raw.get("show_icon")
        if show_icon is not None and not isinstance(show_icon, bool):
            if not isinstance(show_icon, dict) or any(
                str(k) not in {"dot", "full"} or not isinstance(v, bool)
                for k, v in show_icon.items()
            ):
                errors.append(f"topbar island {island_id} show_icon must be a boolean or dot/full boolean map")
        if not isinstance(raw.get("i18n", {}), dict):
            errors.append(f"topbar island {island_id} i18n must be an object")
    plugin_calls = _plugin_calls(trees)
    for item in plugin_calls:
        component_name = str(_literal_keyword(item, "name", "") or "")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", component_name):
            errors.append(f"Plugin name contains unsupported characters: {component_name}")
        component_metadata = _literal_keyword(item, "metadata", None)
        if component_metadata is None:
            warnings.append(f"Plugin {component_name or '<dynamic>'} metadata is dynamic")
        elif not isinstance(component_metadata, dict) or not isinstance(
            component_metadata.get("i18n", {}), dict
        ):
            errors.append(f"Plugin {component_name} metadata.i18n must be an object")
    tool_count = sum(
        1 for item in plugin_calls if str(_literal_keyword(item, "kind", "tool")) == "tool"
    )
    model_count = sum(
        1 for item in plugin_calls if str(_literal_keyword(item, "kind", "tool")) == "model"
    )
    has_setup = bool(call and any(k.arg == "setup" for k in call.keywords))
    has_application = bool(call and any(k.arg == "application_setup" for k in call.keywords))
    return {
        "ok": not errors, "installable": not errors, "path": str(root), "source_type": "pack",
        "pack_id": pack_id, "tool_count": tool_count, "model_count": model_count,
        "has_context_setup": has_setup, "has_application_setup": has_application,
        "frontend_view_count": len(view_ids), "project_tool_count": len(tool_ids),
        "elevated_capabilities": sorted({c for t in trees.values() for c in _scan_elevated_in_tree(t)}),
        "errors": errors, "warnings": warnings,
    }


def _elevated_cap_from_call(node: ast.Call, consts: dict[str, ast.AST]) -> str:
    name = _constructor_name(node)
    if name == "WorkbenchUiSlotContribution":
        return "ui_slots"
    if name == "NotificationInterceptorContribution":
        return "notification_interceptor"
    if name == "WorkbenchThemeContribution":
        return "theme_stylesheet" if str(_literal_keyword(node, "stylesheet", "", consts) or "").strip() else ""
    if name == "ExtensionContribution" and node.args:
        pt = getattr(node.args[0], "id", getattr(node.args[0], "attr", ""))
        return {"WORKBENCH_UI_SLOT": "ui_slots", "NOTIFICATION_INTERCEPTOR": "notification_interceptor"}.get(pt, "")
    return ""


def _scan_elevated_in_tree(tree: ast.AST) -> set[str]:
    consts = _collect_module_constants(tree)
    return {
        cap
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and (cap := _elevated_cap_from_call(node, consts))
    }


def declared_elevated_capabilities_from_source(source: Path) -> tuple[str, ...]:
    """Statically detect elevated capabilities declared by a pack directory without importing it."""
    root = source.resolve()
    if not root.is_dir() or not (root / "__init__.py").is_file():
        return ()
    found: set[str] = set()
    for py_file in sorted(root.rglob("*.py")):
        if "__pycache__" in py_file.parts:
            continue
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        except (OSError, UnicodeError, SyntaxError):
            continue
        found.update(_scan_elevated_in_tree(tree))
    return tuple(sorted(found))


def validate_plugin_source(source: Path) -> dict[str, Any]:
    source = source.resolve()
    if source.is_file():
        return validate_standalone_plugin(source)
    if source.is_dir():
        return validate_pack_directory(source)
    return {
        "ok": False,
        "installable": False,
        "path": str(source),
        "errors": ["Plugin source does not exist"],
        "warnings": [],
    }

