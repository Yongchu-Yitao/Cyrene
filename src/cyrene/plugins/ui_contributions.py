"""Deep UI and Unified Notification typed extension points for PluginPacks."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, TypeAlias
from urllib.parse import urlparse

from cyrene.core.plugin import ExtensionPoint, PluginPack, PluginScope

_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_CSS_VAR_NAME = re.compile(r"^--[a-z][a-z0-9-]{1,63}$")
_ICON_ASSET_EXTS = frozenset({".svg", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".ico"})
_FONT_ASSET_EXTS = frozenset({".woff2", ".woff", ".ttf", ".otf"})
_ESM_EXTS = frozenset({".mjs", ".js"})
_MENU_LOCATIONS = frozenset({
    "file_context_menu",
    "url_context_menu",
    "selection_menu",
    "message_actions",
    "chat_menu",
})
_MENU_ACTION_KINDS = frozenset({"rpc", "open_view", "composer_insert", "slot_event"})
_COMPOSER_KINDS = frozenset({"toggle", "action", "mention_provider"})
_SHORTCUT_SCOPES = frozenset({"global", "chat"})
_SHORTCUT_ACTION_KINDS = frozenset({"rpc", "open_view", "open_page", "slot_event"})
_SEARCH_TARGET_KINDS = frozenset({"plugin_view", "plugin_page", "plugin_settings", "chat", "rpc"})
_TONES = frozenset({"default", "accent", "primary", "green", "amber", "blue", "red", "danger", "neutral"})
_KNOWN_UI_SLOTS = frozenset({
    "shell.overlay",
    "topbar.left",
    "topbar.right.before_plugins",
    "sidebar.rail.top",
    "sidebar.rail.bottom",
    "chat.header.actions",
    "chat.composer.above",
    "chat.composer.toolbar",
    "chat.message.before",
    "chat.message.after",
    "chat.message.footer",
    "chat.right_panel",
    "assistant.home.cards",
    "notification.panel.header",
    "notification.card.extra",
    "notification.toast.override",
})
_DYNAMIC_SLOT_PREFIXES = ("page.", "settings.", "markdown.", "tool_result.")
_SAFE_THEME_TOKEN_PREFIXES = (
    "--bg",
    "--line",
    "--text",
    "--accent",
    "--warn",
    "--err",
    "--info",
    "--magenta",
    "--shell-bg",
    "--shadow-",
    "--canvas-bg",
    "--surface-",
    "--control-",
    "--focus-ring",
    "--wb-card-rim-",
    "--wb-user-bg-",
    "--r-",
    "--mono",
    "--sans",
    "--code-",
    "--hljs-",
)
_DANGEROUS_CSS_VALUE = re.compile(r"(?:url\s*\(|@import|expression\s*\(|javascript:|</style)", re.IGNORECASE)

NotificationChannelHandler: TypeAlias = Callable[
    [Mapping[str, Any]],
    Mapping[str, Any] | Awaitable[Mapping[str, Any]],
]
NotificationInterceptorHandler: TypeAlias = Callable[
    [Mapping[str, Any], Mapping[str, Any]],
    Mapping[str, Any] | None | Awaitable[Mapping[str, Any] | None],
]


def _ident(value: Any, label: str) -> str:
    normalized = str(value or "").strip()
    if not _IDENTIFIER.fullmatch(normalized):
        raise ValueError(f"invalid {label}: {normalized!r}")
    return normalized


def _i18n(value: Any, label: str) -> Mapping[str, Mapping[str, Any]]:
    if not isinstance(value, Mapping) or any(not isinstance(item, Mapping) for item in value.values()):
        raise TypeError(f"{label} i18n must map locales to objects")
    return {str(locale): dict(fields) for locale, fields in value.items()}


def _rel_asset(value: Any, label: str, allowed_exts: frozenset[str], *, required: bool = False) -> str:
    raw = str(value or "").strip().replace("\\", "/")
    if not raw:
        if required:
            raise ValueError(f"{label} is required")
        return ""
    rel = Path(raw)
    if rel.is_absolute() or ".." in rel.parts or any(part.startswith(".") for part in rel.parts):
        raise ValueError(f"{label} must be a relative path inside the pack")
    if rel.suffix.lower() not in allowed_exts:
        raise ValueError(f"{label} must use one of: {', '.join(sorted(allowed_exts))}")
    return raw


def _validate_css_tokens(raw: Any, label: str) -> dict[str, str]:
    if not isinstance(raw, Mapping):
        raise TypeError(f"{label} must be an object")
    clean: dict[str, str] = {}
    for key, val in raw.items():
        var_name = str(key or "").strip()
        if not _CSS_VAR_NAME.fullmatch(var_name):
            raise ValueError(f"{label} contains invalid CSS token name: {var_name!r}")
        if not var_name.startswith(_SAFE_THEME_TOKEN_PREFIXES):
            raise ValueError(f"{label} token is not in the theme allowlist: {var_name!r}")
        text = str(val or "").strip()
        if not text or len(text) > 256 or _DANGEROUS_CSS_VALUE.search(text):
            raise ValueError(f"{label} contains unsafe value for {var_name!r}")
        clean[var_name] = text
    return clean


def validate_network_origin(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw or "*" in raw:
        raise ValueError(f"invalid network origin: {raw!r}")
    parsed = urlparse(raw)
    if parsed.scheme not in {"https", "http"} or not parsed.netloc:
        raise ValueError(f"network origin must be http(s)://host[:port]: {raw!r}")
    if parsed.scheme == "http" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError(f"http network origin is only allowed for loopback: {raw!r}")
    if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
        raise ValueError(f"network origin cannot include a path or query: {raw!r}")
    return f"{parsed.scheme}://{parsed.netloc}"


def _valid_slot_name(name: str) -> bool:
    if name in _KNOWN_UI_SLOTS:
        return True
    for prefix in _DYNAMIC_SLOT_PREFIXES:
        if name.startswith(prefix) and _IDENTIFIER.fullmatch(name[len(prefix):]):
            return True
    return False


# ---------------------------------------------------------------------------
# Notification contributions
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class NotificationCategoryContribution:
    """Custom notification category tab contributed by a PluginPack."""

    id: str
    title: str
    icon_name: str = "bell"
    icon_asset: str = ""
    tone: str = "accent"
    order: int = 100
    i18n: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _ident(self.id, "notification category id"))
        object.__setattr__(self, "title", str(self.title or self.id).strip()[:48])
        object.__setattr__(self, "icon_name", str(self.icon_name or "bell").strip()[:32])
        object.__setattr__(self, "icon_asset", _rel_asset(self.icon_asset, "notification category icon_asset", _ICON_ASSET_EXTS))
        tone = str(self.tone or "accent").strip().lower()
        if tone not in _TONES:
            raise ValueError(f"invalid notification category tone: {tone!r}")
        object.__setattr__(self, "tone", tone)
        if isinstance(self.order, bool) or not isinstance(self.order, int):
            raise TypeError("notification category order must be an integer")
        object.__setattr__(self, "i18n", _i18n(self.i18n, "notification category"))


@dataclass(frozen=True, slots=True)
class NotificationChannelContribution:
    """Pluggable external/local notification delivery channel."""

    id: str
    title: str
    handler: NotificationChannelHandler = field(repr=False, compare=False)
    is_configured: Callable[[], bool] | None = field(default=None, repr=False, compare=False)
    default_enabled: bool = True
    icon_name: str = "bell"
    description: str = ""
    i18n: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _ident(self.id, "notification channel id"))
        object.__setattr__(self, "title", str(self.title or self.id).strip()[:64])
        if not callable(self.handler):
            raise TypeError("notification channel handler must be callable")
        if self.is_configured is not None and not callable(self.is_configured):
            raise TypeError("notification channel is_configured must be callable or None")
        object.__setattr__(self, "default_enabled", bool(self.default_enabled))
        object.__setattr__(self, "icon_name", str(self.icon_name or "bell").strip()[:32])
        object.__setattr__(self, "description", str(self.description or "").strip()[:240])
        object.__setattr__(self, "i18n", _i18n(self.i18n, "notification channel"))


@dataclass(frozen=True, slots=True)
class NotificationInterceptorContribution:
    """Elevated interceptor that may inspect, modify, suppress, or defer notifications."""

    id: str
    handler: NotificationInterceptorHandler = field(repr=False, compare=False)
    priority: int = 100
    title: str = ""
    description: str = ""
    i18n: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _ident(self.id, "notification interceptor id"))
        if not callable(self.handler):
            raise TypeError("notification interceptor handler must be callable")
        if isinstance(self.priority, bool) or not isinstance(self.priority, int) or not (0 <= self.priority <= 1000):
            raise ValueError("notification interceptor priority must be an integer 0..1000")
        object.__setattr__(self, "title", str(self.title or self.id).strip()[:80])
        object.__setattr__(self, "description", str(self.description or "").strip()[:240])
        object.__setattr__(self, "i18n", _i18n(self.i18n, "notification interceptor"))


# ---------------------------------------------------------------------------
# Deep UI contributions (M1–M3)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class WorkbenchThemeContribution:
    """Declarative CSS token theme pack (optional elevated stylesheet)."""

    id: str
    title: str
    appearance: Literal["dark", "light", "both"] = "both"
    tokens: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    fonts: tuple[Mapping[str, Any], ...] = ()
    background: Mapping[str, Any] = field(default_factory=dict)
    code_theme: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    stylesheet: str = ""
    preview_swatches: tuple[str, ...] = ()
    description: str = ""
    i18n: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _ident(self.id, "Workbench theme id"))
        object.__setattr__(self, "title", str(self.title or self.id).strip()[:64])
        if self.appearance not in {"dark", "light", "both"}:
            raise ValueError("Workbench theme appearance must be dark, light, or both")
        if not isinstance(self.tokens, Mapping):
            raise TypeError("Workbench theme tokens must be an object")
        normalized_tokens: dict[str, dict[str, str]] = {}
        for mode, mapping in self.tokens.items():
            if str(mode) not in {"dark", "light"}:
                raise ValueError(f"Workbench theme tokens mode must be dark or light: {mode!r}")
            normalized_tokens[str(mode)] = _validate_css_tokens(mapping, f"Workbench theme tokens.{mode}")
        object.__setattr__(self, "tokens", normalized_tokens)
        normalized_fonts: list[dict[str, str]] = []
        for raw_font in self.fonts:
            if not isinstance(raw_font, Mapping):
                raise TypeError("Workbench theme font entry must be an object")
            family = str(raw_font.get("family") or "").strip()[:64]
            asset = _rel_asset(raw_font.get("asset"), "Workbench theme font asset", _FONT_ASSET_EXTS, required=True)
            if not family:
                raise ValueError("Workbench theme font family is required")
            normalized_fonts.append({
                "family": family,
                "asset": asset,
                "weight": str(raw_font.get("weight") or "400").strip()[:32],
                "style": str(raw_font.get("style") or "normal").strip()[:16],
            })
        object.__setattr__(self, "fonts", tuple(normalized_fonts))
        bg_out: dict[str, Any] = {}
        if isinstance(self.background, Mapping):
            for mode in ("dark", "light"):
                entry = self.background.get(mode)
                if not isinstance(entry, Mapping):
                    continue
                item: dict[str, Any] = {}
                if entry.get("asset"):
                    item["asset"] = _rel_asset(entry.get("asset"), f"Workbench theme background.{mode}.asset", _ICON_ASSET_EXTS)
                if entry.get("color"):
                    color = str(entry.get("color") or "").strip()
                    if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
                        raise ValueError(f"Workbench theme background.{mode}.color must be #rrggbb")
                    item["color"] = color
                if entry.get("opacity") is not None:
                    item["opacity"] = max(0.0, min(1.0, float(entry["opacity"])))
                if entry.get("blur_px") is not None:
                    item["blur_px"] = max(0, min(48, int(entry["blur_px"])))
                if item:
                    bg_out[mode] = item
        object.__setattr__(self, "background", bg_out)
        code_out: dict[str, dict[str, str]] = {}
        if isinstance(self.code_theme, Mapping):
            for mode, mapping in self.code_theme.items():
                if str(mode) in {"dark", "light"}:
                    code_out[str(mode)] = _validate_css_tokens(mapping, f"Workbench theme code_theme.{mode}")
        object.__setattr__(self, "code_theme", code_out)
        object.__setattr__(self, "stylesheet", _rel_asset(self.stylesheet, "Workbench theme stylesheet", frozenset({".css"})))
        swatches = tuple(
            str(s).strip() for s in self.preview_swatches[:5]
            if re.fullmatch(r"#[0-9a-fA-F]{3,8}", str(s or "").strip())
        )
        object.__setattr__(self, "preview_swatches", swatches)
        object.__setattr__(self, "description", str(self.description or "").strip()[:200])
        object.__setattr__(self, "i18n", _i18n(self.i18n, "Workbench theme"))


@dataclass(frozen=True, slots=True)
class WorkbenchSettingsPageContribution:
    """Plugin-owned settings tab with auto-rendered schema form or custom view/slot."""

    id: str
    title: str
    description: str = ""
    icon_name: str = "plug"
    icon_asset: str = ""
    group: str = "plugins"
    order: int = 100
    view: str = ""
    slot_id: str = ""
    fields: tuple[Mapping[str, Any], ...] = ()
    i18n: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _ident(self.id, "Workbench settings page id"))
        object.__setattr__(self, "title", str(self.title or self.id).strip()[:64])
        object.__setattr__(self, "description", str(self.description or "").strip()[:240])
        object.__setattr__(self, "icon_name", str(self.icon_name or "plug").strip()[:32])
        object.__setattr__(self, "icon_asset", _rel_asset(self.icon_asset, "Workbench settings page icon_asset", _ICON_ASSET_EXTS))
        object.__setattr__(self, "group", str(self.group or "plugins").strip()[:48])
        if isinstance(self.order, bool) or not isinstance(self.order, int):
            raise TypeError("Workbench settings page order must be an integer")
        if self.view:
            object.__setattr__(self, "view", _ident(self.view, "Workbench settings page view"))
        if self.slot_id:
            object.__setattr__(self, "slot_id", str(self.slot_id).strip())
        object.__setattr__(self, "fields", tuple(dict(item) for item in self.fields if isinstance(item, Mapping)))
        object.__setattr__(self, "i18n", _i18n(self.i18n, "Workbench settings page"))


@dataclass(frozen=True, slots=True)
class WorkbenchPageContribution:
    """Top-level full-page Workbench module in the primary navigation dock."""

    id: str
    title: str
    subtitle: str = ""
    icon_name: str = "sparkles"
    icon_asset: str = ""
    icon_text: str = ""
    view: str = ""
    slot_id: str = ""
    order: int = 100
    i18n: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _ident(self.id, "Workbench page id"))
        object.__setattr__(self, "title", str(self.title or self.id).strip()[:48])
        object.__setattr__(self, "subtitle", str(self.subtitle or "").strip()[:120])
        object.__setattr__(self, "icon_name", str(self.icon_name or "sparkles").strip()[:32])
        object.__setattr__(self, "icon_asset", _rel_asset(self.icon_asset, "Workbench page icon_asset", _ICON_ASSET_EXTS))
        object.__setattr__(self, "icon_text", str(self.icon_text or "").strip()[:4])
        if not self.view and not self.slot_id:
            raise ValueError("Workbench page requires either view or slot_id")
        if self.view:
            object.__setattr__(self, "view", _ident(self.view, "Workbench page view"))
        if self.slot_id:
            object.__setattr__(self, "slot_id", str(self.slot_id).strip())
        if isinstance(self.order, bool) or not isinstance(self.order, int):
            raise TypeError("Workbench page order must be an integer")
        object.__setattr__(self, "i18n", _i18n(self.i18n, "Workbench page"))


@dataclass(frozen=True, slots=True)
class WorkbenchMenuItemContribution:
    """Declarative menu item injected into file/url/selection/message/chat menus."""

    id: str
    location: str
    title: str
    action_kind: str = "rpc"
    method: str = ""
    view: str = ""
    view_mode: Literal["split", "modal"] = "split"
    template: str = ""
    event_name: str = ""
    icon_name: str = ""
    icon_asset: str = ""
    tone: str = "default"
    when: Mapping[str, Any] = field(default_factory=dict)
    order: int = 100
    i18n: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _ident(self.id, "Workbench menu item id"))
        if self.location not in _MENU_LOCATIONS:
            raise ValueError(f"unsupported Workbench menu location: {self.location!r}")
        object.__setattr__(self, "title", str(self.title or self.id).strip()[:64])
        if self.action_kind not in _MENU_ACTION_KINDS:
            raise ValueError(f"unsupported Workbench menu action_kind: {self.action_kind!r}")
        if self.action_kind == "rpc":
            object.__setattr__(self, "method", _ident(self.method, "Workbench menu method"))
        elif self.action_kind == "open_view":
            object.__setattr__(self, "view", _ident(self.view, "Workbench menu view"))
        elif self.action_kind == "slot_event":
            object.__setattr__(self, "event_name", _ident(self.event_name, "Workbench menu event_name"))
        if self.view_mode not in {"split", "modal"}:
            raise ValueError("Workbench menu view_mode must be split or modal")
        object.__setattr__(self, "template", str(self.template or "")[:2000])
        object.__setattr__(self, "icon_name", str(self.icon_name or "").strip()[:32])
        object.__setattr__(self, "icon_asset", _rel_asset(self.icon_asset, "Workbench menu icon_asset", _ICON_ASSET_EXTS))
        tone = str(self.tone or "default").strip().lower()
        if tone not in _TONES:
            raise ValueError(f"invalid Workbench menu tone: {tone!r}")
        object.__setattr__(self, "tone", tone)
        object.__setattr__(self, "when", dict(self.when) if isinstance(self.when, Mapping) else {})
        if isinstance(self.order, bool) or not isinstance(self.order, int):
            raise TypeError("Workbench menu order must be an integer")
        object.__setattr__(self, "i18n", _i18n(self.i18n, "Workbench menu item"))


@dataclass(frozen=True, slots=True)
class WorkbenchComposerItemContribution:
    """Declarative toggle, action button, or @mention completion provider for the chat composer."""

    id: str
    kind: Literal["toggle", "action", "mention_provider"]
    title: str
    description: str = ""
    icon_name: str = "sparkles"
    icon_asset: str = ""
    icon_text: str = ""
    default_active: bool = False
    trigger_prefix: str = ""
    method: str = ""
    view: str = ""
    order: int = 100
    i18n: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _ident(self.id, "Workbench composer item id"))
        if self.kind not in _COMPOSER_KINDS:
            raise ValueError(f"unsupported Workbench composer item kind: {self.kind!r}")
        object.__setattr__(self, "title", str(self.title or self.id).strip()[:48])
        object.__setattr__(self, "description", str(self.description or "").strip()[:160])
        object.__setattr__(self, "icon_name", str(self.icon_name or "sparkles").strip()[:32])
        object.__setattr__(self, "icon_asset", _rel_asset(self.icon_asset, "Workbench composer icon_asset", _ICON_ASSET_EXTS))
        object.__setattr__(self, "icon_text", str(self.icon_text or "").strip()[:4])
        object.__setattr__(self, "default_active", bool(self.default_active))
        if self.kind == "mention_provider":
            prefix = str(self.trigger_prefix or "").strip()
            if not prefix or len(prefix) > 16 or " " in prefix:
                raise ValueError("mention_provider requires a short trigger_prefix without spaces")
            object.__setattr__(self, "trigger_prefix", prefix)
            object.__setattr__(self, "method", _ident(self.method, "mention_provider method"))
        elif self.kind == "action":
            if not self.method and not self.view:
                raise ValueError("composer action requires method or view")
            if self.method:
                object.__setattr__(self, "method", _ident(self.method, "composer action method"))
            if self.view:
                object.__setattr__(self, "view", _ident(self.view, "composer action view"))
        elif self.method:
            object.__setattr__(self, "method", _ident(self.method, "composer toggle method"))
        if isinstance(self.order, bool) or not isinstance(self.order, int):
            raise TypeError("Workbench composer item order must be an integer")
        object.__setattr__(self, "i18n", _i18n(self.i18n, "Workbench composer item"))


@dataclass(frozen=True, slots=True)
class WorkbenchShortcutContribution:
    """Plugin-contributed keyboard shortcut integrated with Settings → Shortcuts."""

    id: str
    title: str
    keys: tuple[str, ...]
    description: str = ""
    scope: Literal["global", "chat"] = "global"
    action_kind: Literal["rpc", "open_view", "open_page", "slot_event"] = "open_view"
    method: str = ""
    view: str = ""
    page_id: str = ""
    event_name: str = ""
    i18n: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _ident(self.id, "Workbench shortcut id"))
        object.__setattr__(self, "title", str(self.title or self.id).strip()[:64])
        object.__setattr__(self, "description", str(self.description or "").strip()[:160])
        if not isinstance(self.keys, (list, tuple)) or not self.keys:
            raise ValueError("Workbench shortcut keys must be a non-empty array")
        object.__setattr__(self, "keys", tuple(str(k or "").strip() for k in self.keys if str(k or "").strip()))
        if not self.keys:
            raise ValueError("Workbench shortcut keys cannot be empty")
        if self.scope not in _SHORTCUT_SCOPES:
            raise ValueError(f"invalid Workbench shortcut scope: {self.scope!r}")
        if self.action_kind not in _SHORTCUT_ACTION_KINDS:
            raise ValueError(f"invalid Workbench shortcut action_kind: {self.action_kind!r}")
        if self.action_kind == "rpc":
            object.__setattr__(self, "method", _ident(self.method, "Workbench shortcut method"))
        elif self.action_kind == "open_view":
            object.__setattr__(self, "view", _ident(self.view, "Workbench shortcut view"))
        elif self.action_kind == "open_page":
            object.__setattr__(self, "page_id", _ident(self.page_id, "Workbench shortcut page_id"))
        elif self.action_kind == "slot_event":
            object.__setattr__(self, "event_name", _ident(self.event_name, "Workbench shortcut event_name"))
        object.__setattr__(self, "i18n", _i18n(self.i18n, "Workbench shortcut"))


@dataclass(frozen=True, slots=True)
class WorkbenchSearchPresenterContribution:
    """Presentation & click-navigation contract for a plugin search result_type."""

    result_type: str
    title: str
    icon_name: str = "sparkles"
    icon_asset: str = ""
    target_kind: Literal["plugin_view", "plugin_page", "plugin_settings", "chat", "rpc"] = "plugin_view"
    view: str = ""
    page_id: str = ""
    method: str = ""
    i18n: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "result_type", _ident(self.result_type, "search presenter result_type"))
        object.__setattr__(self, "title", str(self.title or self.result_type).strip()[:48])
        object.__setattr__(self, "icon_name", str(self.icon_name or "sparkles").strip()[:32])
        object.__setattr__(self, "icon_asset", _rel_asset(self.icon_asset, "search presenter icon_asset", _ICON_ASSET_EXTS))
        if self.target_kind not in _SEARCH_TARGET_KINDS:
            raise ValueError(f"invalid search presenter target_kind: {self.target_kind!r}")
        if self.view:
            object.__setattr__(self, "view", _ident(self.view, "search presenter view"))
        if self.page_id:
            object.__setattr__(self, "page_id", _ident(self.page_id, "search presenter page_id"))
        if self.method:
            object.__setattr__(self, "method", _ident(self.method, "search presenter method"))
        object.__setattr__(self, "i18n", _i18n(self.i18n, "search presenter"))


@dataclass(frozen=True, slots=True)
class MarkdownRendererContribution:
    """Custom fenced-code language or :::directive block renderer."""

    id: str
    fence_languages: tuple[str, ...] = ()
    directive_names: tuple[str, ...] = ()
    view: str = ""
    slot_id: str = ""
    title: str = ""
    i18n: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _ident(self.id, "Markdown renderer id"))
        langs = tuple(dict.fromkeys(str(item or "").strip().lower() for item in self.fence_languages if str(item or "").strip()))
        dirs = tuple(dict.fromkeys(str(item or "").strip().lower() for item in self.directive_names if str(item or "").strip()))
        if not langs and not dirs:
            raise ValueError("Markdown renderer must declare fence_languages or directive_names")
        if not self.view and not self.slot_id:
            raise ValueError("Markdown renderer requires view or slot_id")
        object.__setattr__(self, "fence_languages", langs)
        object.__setattr__(self, "directive_names", dirs)
        if self.view:
            object.__setattr__(self, "view", _ident(self.view, "Markdown renderer view"))
        if self.slot_id:
            object.__setattr__(self, "slot_id", str(self.slot_id).strip())
        object.__setattr__(self, "title", str(self.title or self.id).strip()[:64])
        object.__setattr__(self, "i18n", _i18n(self.i18n, "Markdown renderer"))


@dataclass(frozen=True, slots=True)
class ToolResultRendererContribution:
    """Cross-pack custom renderer for any tool's result card."""

    id: str
    tool_names: tuple[str, ...]
    view: str = ""
    slot_id: str = ""
    priority: int = 100
    title: str = ""
    i18n: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _ident(self.id, "Tool result renderer id"))
        names = tuple(dict.fromkeys(str(item or "").strip() for item in self.tool_names if str(item or "").strip()))
        if not names:
            raise ValueError("Tool result renderer must declare at least one tool name")
        if not self.view and not self.slot_id:
            raise ValueError("Tool result renderer requires view or slot_id")
        object.__setattr__(self, "tool_names", names)
        if self.view:
            object.__setattr__(self, "view", _ident(self.view, "Tool result renderer view"))
        if self.slot_id:
            object.__setattr__(self, "slot_id", str(self.slot_id).strip())
        if isinstance(self.priority, bool) or not isinstance(self.priority, int):
            raise TypeError("Tool result renderer priority must be an integer")
        object.__setattr__(self, "title", str(self.title or self.id).strip()[:64])
        object.__setattr__(self, "i18n", _i18n(self.i18n, "Tool result renderer"))


@dataclass(frozen=True, slots=True)
class MessageDecoratorContribution:
    """Declarative badge/chip or slot mounted on chat message header/footer."""

    id: str
    position: Literal["header", "footer"] = "footer"
    roles: tuple[str, ...] = ("assistant",)
    meta_key: str = ""
    badge_label: str = ""
    tone: str = "neutral"
    action_method: str = ""
    action_label: str = ""
    slot_id: str = ""
    i18n: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _ident(self.id, "Message decorator id"))
        if self.position not in {"header", "footer"}:
            raise ValueError("Message decorator position must be header or footer")
        roles = tuple(dict.fromkeys(str(r or "").strip().lower() for r in self.roles if str(r or "").strip()))
        if not roles or any(r not in {"user", "assistant", "system"} for r in roles):
            raise ValueError("Message decorator roles must be user, assistant, or system")
        object.__setattr__(self, "roles", roles)
        object.__setattr__(self, "meta_key", str(self.meta_key or "").strip()[:64])
        object.__setattr__(self, "badge_label", str(self.badge_label or "").strip()[:48])
        tone = str(self.tone or "neutral").strip().lower()
        if tone not in _TONES:
            raise ValueError(f"invalid Message decorator tone: {tone!r}")
        object.__setattr__(self, "tone", tone)
        if self.action_method:
            object.__setattr__(self, "action_method", _ident(self.action_method, "Message decorator action_method"))
        object.__setattr__(self, "action_label", str(self.action_label or "").strip()[:48])
        object.__setattr__(self, "slot_id", str(self.slot_id or "").strip())
        object.__setattr__(self, "i18n", _i18n(self.i18n, "Message decorator"))


@dataclass(frozen=True, slots=True)
class WorkbenchUiSlotContribution:
    """Elevated runtime ESM module mounted inside named Workbench <PluginSlot>s."""

    id: str
    entry: str
    slots: tuple[str, ...]
    order: int = 100
    title: str = ""
    i18n: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _ident(self.id, "Workbench UI slot id"))
        object.__setattr__(self, "entry", _rel_asset(self.entry, "Workbench UI slot entry", _ESM_EXTS, required=True))
        if not isinstance(self.slots, (list, tuple)) or not self.slots:
            raise ValueError("Workbench UI slot contribution must declare at least one slot name")
        normalized = tuple(dict.fromkeys(str(s or "").strip() for s in self.slots if str(s or "").strip()))
        invalid = [s for s in normalized if not _valid_slot_name(s)]
        if invalid:
            raise ValueError("unsupported Workbench UI slot names: " + ", ".join(invalid))
        object.__setattr__(self, "slots", normalized)
        if isinstance(self.order, bool) or not isinstance(self.order, int):
            raise TypeError("Workbench UI slot order must be an integer")
        object.__setattr__(self, "title", str(self.title or self.id).strip()[:64])
        object.__setattr__(self, "i18n", _i18n(self.i18n, "Workbench UI slot"))


# ---------------------------------------------------------------------------
# Extension Points
# ---------------------------------------------------------------------------

NOTIFICATION_CATEGORY = ExtensionPoint[NotificationCategoryContribution](
    "cyrene.notification.category", PluginScope.APPLICATION, lambda v: isinstance(v, NotificationCategoryContribution),
)
NOTIFICATION_CHANNEL = ExtensionPoint[NotificationChannelContribution](
    "cyrene.notification.channel", PluginScope.APPLICATION, lambda v: isinstance(v, NotificationChannelContribution),
)
NOTIFICATION_INTERCEPTOR = ExtensionPoint[NotificationInterceptorContribution](
    "cyrene.notification.interceptor", PluginScope.APPLICATION, lambda v: isinstance(v, NotificationInterceptorContribution),
)
WORKBENCH_THEME = ExtensionPoint[WorkbenchThemeContribution](
    "cyrene.workbench.theme", PluginScope.APPLICATION, lambda v: isinstance(v, WorkbenchThemeContribution),
)
WORKBENCH_SETTINGS_PAGE = ExtensionPoint[WorkbenchSettingsPageContribution](
    "cyrene.workbench.settings_page", PluginScope.APPLICATION, lambda v: isinstance(v, WorkbenchSettingsPageContribution),
)
WORKBENCH_PAGE = ExtensionPoint[WorkbenchPageContribution](
    "cyrene.workbench.page", PluginScope.APPLICATION, lambda v: isinstance(v, WorkbenchPageContribution),
)
WORKBENCH_MENU_ITEM = ExtensionPoint[WorkbenchMenuItemContribution](
    "cyrene.workbench.menu_item", PluginScope.APPLICATION, lambda v: isinstance(v, WorkbenchMenuItemContribution),
)
WORKBENCH_COMPOSER_ITEM = ExtensionPoint[WorkbenchComposerItemContribution](
    "cyrene.workbench.composer_item", PluginScope.APPLICATION, lambda v: isinstance(v, WorkbenchComposerItemContribution),
)
WORKBENCH_SHORTCUT = ExtensionPoint[WorkbenchShortcutContribution](
    "cyrene.workbench.shortcut", PluginScope.APPLICATION, lambda v: isinstance(v, WorkbenchShortcutContribution),
)
WORKBENCH_SEARCH_PRESENTER = ExtensionPoint[WorkbenchSearchPresenterContribution](
    "cyrene.workbench.search_presenter", PluginScope.APPLICATION, lambda v: isinstance(v, WorkbenchSearchPresenterContribution),
)
MARKDOWN_RENDERER = ExtensionPoint[MarkdownRendererContribution](
    "cyrene.workbench.markdown_renderer", PluginScope.APPLICATION, lambda v: isinstance(v, MarkdownRendererContribution),
)
TOOL_RESULT_RENDERER = ExtensionPoint[ToolResultRendererContribution](
    "cyrene.workbench.tool_result_renderer", PluginScope.APPLICATION, lambda v: isinstance(v, ToolResultRendererContribution),
)
MESSAGE_DECORATOR = ExtensionPoint[MessageDecoratorContribution](
    "cyrene.workbench.message_decorator", PluginScope.APPLICATION, lambda v: isinstance(v, MessageDecoratorContribution),
)
WORKBENCH_UI_SLOT = ExtensionPoint[WorkbenchUiSlotContribution](
    "cyrene.workbench.ui_slot", PluginScope.APPLICATION, lambda v: isinstance(v, WorkbenchUiSlotContribution),
)


# ---------------------------------------------------------------------------
# Accessors & Serializers
# ---------------------------------------------------------------------------


def _cid(pack: PluginPack, local_id: str) -> str:
    return f"{pack.id}/{local_id}"


def serialize_notification_category(pack: PluginPack, value: NotificationCategoryContribution) -> dict[str, Any]:
    return {
        "id": _cid(pack, value.id),
        "local_id": value.id,
        "pack_id": pack.id,
        "title": value.title,
        "icon_name": value.icon_name,
        "icon_asset": value.icon_asset,
        "tone": value.tone,
        "order": value.order,
        "i18n": dict(value.i18n),
    }


def serialize_notification_channel(pack: PluginPack, value: NotificationChannelContribution) -> dict[str, Any]:
    configured = True
    if callable(value.is_configured):
        try:
            configured = bool(value.is_configured())
        except Exception:
            configured = False
    return {
        "id": _cid(pack, value.id),
        "local_id": value.id,
        "pack_id": pack.id,
        "title": value.title,
        "description": value.description,
        "icon_name": value.icon_name,
        "default_enabled": value.default_enabled,
        "configured": configured,
        "i18n": dict(value.i18n),
    }


def serialize_workbench_theme(pack: PluginPack, value: WorkbenchThemeContribution, *, stylesheet_trusted: bool = False) -> dict[str, Any]:
    return {
        "id": _cid(pack, value.id),
        "local_id": value.id,
        "pack_id": pack.id,
        "title": value.title,
        "description": value.description,
        "appearance": value.appearance,
        "tokens": {mode: dict(vals) for mode, vals in value.tokens.items()},
        "fonts": [dict(font) for font in value.fonts],
        "background": dict(value.background),
        "code_theme": {mode: dict(vals) for mode, vals in value.code_theme.items()},
        "stylesheet": value.stylesheet if (value.stylesheet and stylesheet_trusted) else "",
        "has_stylesheet": bool(value.stylesheet),
        "preview_swatches": list(value.preview_swatches),
        "i18n": dict(value.i18n),
    }


def serialize_workbench_settings_page(pack: PluginPack, value: WorkbenchSettingsPageContribution) -> dict[str, Any]:
    return {
        "id": f"plugin:{pack.id}/{value.id}",
        "local_id": value.id,
        "pack_id": pack.id,
        "title": value.title,
        "description": value.description,
        "icon_name": value.icon_name,
        "icon_asset": value.icon_asset,
        "group": value.group,
        "order": value.order,
        "view": value.view,
        "slot_id": value.slot_id,
        "fields": [dict(item) for item in value.fields],
        "i18n": dict(value.i18n),
    }


def serialize_workbench_page(pack: PluginPack, value: WorkbenchPageContribution) -> dict[str, Any]:
    return {
        "id": f"plugin:{pack.id}/{value.id}",
        "local_id": value.id,
        "pack_id": pack.id,
        "title": value.title,
        "subtitle": value.subtitle,
        "icon_name": value.icon_name,
        "icon_asset": value.icon_asset,
        "icon_text": value.icon_text,
        "view": value.view,
        "slot_id": value.slot_id,
        "order": value.order,
        "i18n": dict(value.i18n),
    }


def serialize_workbench_menu_item(pack: PluginPack, value: WorkbenchMenuItemContribution) -> dict[str, Any]:
    return {
        "id": _cid(pack, value.id),
        "local_id": value.id,
        "pack_id": pack.id,
        "location": value.location,
        "title": value.title,
        "action_kind": value.action_kind,
        "method": value.method,
        "view": value.view,
        "view_mode": value.view_mode,
        "template": value.template,
        "event_name": value.event_name,
        "icon_name": value.icon_name,
        "icon_asset": value.icon_asset,
        "tone": value.tone,
        "when": dict(value.when),
        "order": value.order,
        "i18n": dict(value.i18n),
    }


def serialize_workbench_composer_item(pack: PluginPack, value: WorkbenchComposerItemContribution) -> dict[str, Any]:
    return {
        "id": _cid(pack, value.id),
        "local_id": value.id,
        "pack_id": pack.id,
        "kind": value.kind,
        "title": value.title,
        "description": value.description,
        "icon_name": value.icon_name,
        "icon_asset": value.icon_asset,
        "icon_text": value.icon_text,
        "default_active": value.default_active,
        "trigger_prefix": value.trigger_prefix,
        "method": value.method,
        "view": value.view,
        "order": value.order,
        "i18n": dict(value.i18n),
    }


def serialize_workbench_shortcut(pack: PluginPack, value: WorkbenchShortcutContribution) -> dict[str, Any]:
    return {
        "id": f"plugin:{pack.id}/{value.id}",
        "local_id": value.id,
        "pack_id": pack.id,
        "title": value.title,
        "description": value.description,
        "keys": list(value.keys),
        "scope": value.scope,
        "action_kind": value.action_kind,
        "method": value.method,
        "view": value.view,
        "page_id": value.page_id,
        "event_name": value.event_name,
        "i18n": dict(value.i18n),
    }


def serialize_workbench_search_presenter(pack: PluginPack, value: WorkbenchSearchPresenterContribution) -> dict[str, Any]:
    return {
        "result_type": value.result_type,
        "pack_id": pack.id,
        "title": value.title,
        "icon_name": value.icon_name,
        "icon_asset": value.icon_asset,
        "target_kind": value.target_kind,
        "view": value.view,
        "page_id": value.page_id,
        "method": value.method,
        "i18n": dict(value.i18n),
    }


def serialize_markdown_renderer(pack: PluginPack, value: MarkdownRendererContribution) -> dict[str, Any]:
    return {
        "id": _cid(pack, value.id),
        "local_id": value.id,
        "pack_id": pack.id,
        "fence_languages": list(value.fence_languages),
        "directive_names": list(value.directive_names),
        "view": value.view,
        "slot_id": value.slot_id,
        "title": value.title,
        "i18n": dict(value.i18n),
    }


def serialize_tool_result_renderer(pack: PluginPack, value: ToolResultRendererContribution) -> dict[str, Any]:
    return {
        "id": _cid(pack, value.id),
        "local_id": value.id,
        "pack_id": pack.id,
        "tool_names": list(value.tool_names),
        "priority": value.priority,
        "view": value.view,
        "slot_id": value.slot_id,
        "title": value.title,
        "i18n": dict(value.i18n),
    }


def serialize_message_decorator(pack: PluginPack, value: MessageDecoratorContribution) -> dict[str, Any]:
    return {
        "id": _cid(pack, value.id),
        "local_id": value.id,
        "pack_id": pack.id,
        "position": value.position,
        "roles": list(value.roles),
        "meta_key": value.meta_key,
        "badge_label": value.badge_label,
        "tone": value.tone,
        "action_method": value.action_method,
        "action_label": value.action_label,
        "slot_id": value.slot_id,
        "i18n": dict(value.i18n),
    }


def serialize_workbench_ui_slot(pack: PluginPack, value: WorkbenchUiSlotContribution, *, trusted: bool) -> dict[str, Any]:
    return {
        "id": _cid(pack, value.id),
        "local_id": value.id,
        "pack_id": pack.id,
        "entry": value.entry,
        "slots": list(value.slots),
        "order": value.order,
        "title": value.title,
        "trusted": bool(trusted),
        "i18n": dict(value.i18n),
    }


def validate_extended_ui_contributions(pack: PluginPack, view_ids: set[str]) -> None:
    """Validate cross-references between deep UI/notification contributions and pack views."""

    def _require_unique(items: Sequence[Any], attr: str, kind: str) -> None:
        ids = [getattr(item, attr) for item in items]
        if len(ids) != len(set(ids)):
            raise ValueError(f"Plugin pack contains duplicate {kind} ids: {pack.id}")

    _require_unique(pack.extensions.values(NOTIFICATION_CATEGORY), "id", "notification category")
    _require_unique(pack.extensions.values(NOTIFICATION_CHANNEL), "id", "notification channel")
    _require_unique(pack.extensions.values(NOTIFICATION_INTERCEPTOR), "id", "notification interceptor")
    _require_unique(pack.extensions.values(WORKBENCH_THEME), "id", "Workbench theme")
    _require_unique(pack.extensions.values(WORKBENCH_SETTINGS_PAGE), "id", "Workbench settings page")
    _require_unique(pack.extensions.values(WORKBENCH_PAGE), "id", "Workbench page")
    _require_unique(pack.extensions.values(WORKBENCH_MENU_ITEM), "id", "Workbench menu item")
    _require_unique(pack.extensions.values(WORKBENCH_COMPOSER_ITEM), "id", "Workbench composer item")
    _require_unique(pack.extensions.values(WORKBENCH_SHORTCUT), "id", "Workbench shortcut")
    _require_unique(pack.extensions.values(WORKBENCH_SEARCH_PRESENTER), "result_type", "Workbench search presenter")
    _require_unique(pack.extensions.values(MARKDOWN_RENDERER), "id", "Markdown renderer")
    _require_unique(pack.extensions.values(TOOL_RESULT_RENDERER), "id", "Tool result renderer")
    _require_unique(pack.extensions.values(MESSAGE_DECORATOR), "id", "Message decorator")
    _require_unique(pack.extensions.values(WORKBENCH_UI_SLOT), "id", "Workbench UI slot")

    for point, label in (
        (WORKBENCH_SETTINGS_PAGE, "Workbench settings page"),
        (WORKBENCH_PAGE, "Workbench page"),
        (WORKBENCH_MENU_ITEM, "Workbench menu item"),
        (WORKBENCH_COMPOSER_ITEM, "Workbench composer item"),
        (WORKBENCH_SHORTCUT, "Workbench shortcut"),
        (WORKBENCH_SEARCH_PRESENTER, "Workbench search presenter"),
        (MARKDOWN_RENDERER, "Markdown renderer"),
        (TOOL_RESULT_RENDERER, "Tool result renderer"),
    ):
        for item in pack.extensions.values(point):
            view = getattr(item, "view", "")
            if view and view not in view_ids:
                raise ValueError(f"{label} references missing view: {view}")


__all__ = [
    "MARKDOWN_RENDERER",
    "MESSAGE_DECORATOR",
    "NOTIFICATION_CATEGORY",
    "NOTIFICATION_CHANNEL",
    "NOTIFICATION_INTERCEPTOR",
    "TOOL_RESULT_RENDERER",
    "WORKBENCH_COMPOSER_ITEM",
    "WORKBENCH_MENU_ITEM",
    "WORKBENCH_PAGE",
    "WORKBENCH_SEARCH_PRESENTER",
    "WORKBENCH_SETTINGS_PAGE",
    "WORKBENCH_SHORTCUT",
    "WORKBENCH_THEME",
    "WORKBENCH_UI_SLOT",
    "MarkdownRendererContribution",
    "MessageDecoratorContribution",
    "NotificationCategoryContribution",
    "NotificationChannelContribution",
    "NotificationChannelHandler",
    "NotificationInterceptorContribution",
    "NotificationInterceptorHandler",
    "ToolResultRendererContribution",
    "WorkbenchComposerItemContribution",
    "WorkbenchMenuItemContribution",
    "WorkbenchPageContribution",
    "WorkbenchSearchPresenterContribution",
    "WorkbenchSettingsPageContribution",
    "WorkbenchShortcutContribution",
    "WorkbenchThemeContribution",
    "WorkbenchUiSlotContribution",
    "serialize_markdown_renderer",
    "serialize_message_decorator",
    "serialize_notification_category",
    "serialize_notification_channel",
    "serialize_tool_result_renderer",
    "serialize_workbench_composer_item",
    "serialize_workbench_menu_item",
    "serialize_workbench_page",
    "serialize_workbench_search_presenter",
    "serialize_workbench_settings_page",
    "serialize_workbench_shortcut",
    "serialize_workbench_theme",
    "serialize_workbench_ui_slot",
    "validate_extended_ui_contributions",
    "validate_network_origin",
]
