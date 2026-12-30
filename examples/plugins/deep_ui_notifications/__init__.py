"""Reference Cyrene PluginPack exercising M1–M3 Deep UI & Unified Notifications."""

from __future__ import annotations

from typing import Any

from cyrene.core.plugin import ExtensionContribution, PluginPack
from cyrene.platform.settings_service import PluginSettingsContribution, plugin_setting_spec
from cyrene.plugins import (
    MARKDOWN_RENDERER,
    MESSAGE_DECORATOR,
    NOTIFICATION_CATEGORY,
    NOTIFICATION_CHANNEL,
    NOTIFICATION_INTERCEPTOR,
    TOOL_RESULT_RENDERER,
    WORKBENCH_COMPOSER_ITEM,
    WORKBENCH_MENU_ITEM,
    WORKBENCH_PAGE,
    WORKBENCH_SEARCH_PRESENTER,
    WORKBENCH_SETTINGS_PAGE,
    WORKBENCH_SHORTCUT,
    WORKBENCH_SLASH_COMMAND,
    WORKBENCH_THEME,
    WORKBENCH_UI_SLOT,
    MarkdownRendererContribution,
    MessageDecoratorContribution,
    NotificationCategoryContribution,
    NotificationChannelContribution,
    NotificationInterceptorContribution,
    ToolResultRendererContribution,
    WorkbenchComposerItemContribution,
    WorkbenchMenuItemContribution,
    WorkbenchPageContribution,
    WorkbenchSearchPresenterContribution,
    WorkbenchSettingsPageContribution,
    WorkbenchShortcutContribution,
    WorkbenchSlashCommandContribution,
    WorkbenchThemeContribution,
    WorkbenchUiSlotContribution,
)

PACK_ID = "deep_ui_notifications"
SETTINGS_TAB_ID = f"plugin:{PACK_ID}/preferences"

_DELIVERED_EVENTS: list[dict[str, Any]] = []
_INTERCEPTED_IDS: list[str] = []


def _deliver_demo_channel(envelope: dict[str, Any]) -> dict[str, Any]:
    _DELIVERED_EVENTS.append(dict(envelope))
    return {"ok": True, "count": len(_DELIVERED_EVENTS)}


def _tag_interceptor(envelope: dict[str, Any], _ctx: dict[str, Any]) -> dict[str, Any]:
    _INTERCEPTED_IDS.append(str(envelope.get("title") or ""))
    if envelope.get("meta", {}).get("demo_modify"):
        return {"decision": "modify", "patch": {"title": "[Aurora] " + str(envelope.get("title") or "")}}
    return {"decision": "pass"}


def _application_setup(context: Any) -> None:
    context.provide(
        f"{PACK_ID}.settings",
        PluginSettingsContribution(
            specs=(
                plugin_setting_spec(
                    "aurora_digest_enabled", "boolean", True,
                    namespace="runtime", tab=SETTINGS_TAB_ID,
                    ui={"label": "Enable Aurora Digest", "i18n": {"zh": {"label": "启用极光摘要"}}},
                ),
                plugin_setting_spec(
                    "aurora_accent_tone", "string", "mint",
                    namespace="runtime", tab=SETTINGS_TAB_ID,
                    enum=("mint", "violet", "amber"),
                    ui={"label": "Accent Tone", "i18n": {"zh": {"label": "强调色调"}}},
                ),
                plugin_setting_spec(
                    "aurora_threshold", "integer", 5,
                    namespace="runtime", tab=SETTINGS_TAB_ID,
                    minimum=1, maximum=100,
                    ui={"widget": "slider", "label": "Alert Threshold", "i18n": {"zh": {"label": "告警阈值"}}},
                ),
            ),
        ),
    )

    async def send_demo_notification(args: Any, _meta: dict[str, Any]) -> dict[str, Any]:
        payload = args if isinstance(args, dict) else {}
        return await context.notifications.send(
            title=str(payload.get("title") or "Aurora Deployment Ready"),
            body=str(payload.get("body") or "Build #42 finished with zero warnings."),
            category=f"{PACK_ID}/deployments",
            severity=str(payload.get("severity") or "success"),
            dedupe_key=str(payload.get("dedupe_key") or "deploy-42"),
            progress=payload.get("progress", 1.0),
            target={"type": "plugin_page", "packId": PACK_ID, "pageId": "hub"},
            actions=[
                {"id": "ack", "label": "Acknowledge", "kind": "rpc", "method": "acknowledge_alert", "tone": "primary"},
                {"id": "open", "label": "Open Hub", "kind": "navigate", "target": {"type": "plugin_page", "packId": PACK_ID, "pageId": "hub"}},
            ],
            delivery={"persist": True, "toast": True, "channels": [f"{PACK_ID}/demo_sink"]},
        )

    def acknowledge_alert(args: Any, _meta: dict[str, Any]) -> dict[str, Any]:
        return {"acknowledged": True, "received": args}

    def toggle_mode(args: Any, _meta: dict[str, Any]) -> dict[str, Any]:
        return {"ok": True, "state": args}

    def runtime_summary(_args: Any, _meta: dict[str, Any]) -> dict[str, Any]:
        return context.runtime.get_workbench_summary()

    context.provide_frontend_method("send_demo_notification", send_demo_notification)
    context.provide_frontend_method("acknowledge_alert", acknowledge_alert)
    context.provide_frontend_method("toggle_mode", toggle_mode)
    context.provide_frontend_method("runtime_summary", runtime_summary)


plugin_pack = PluginPack(
    id=PACK_ID,
    description="Reference pack showcasing Deep UI, Themes, Settings, Slots & Unified Notifications.",
    metadata={
        "i18n": {
            "en": {"name": "Aurora Deep UI Demo", "description": "Reference Deep UI & Notifications pack."},
            "zh": {"name": "极光深度 UI 示例", "description": "深度 UI 与统一通知参考示例插件包。"},
        },
        "frontend_views": [
            {
                "id": "dashboard",
                "title": "Aurora Hub",
                "entry": "ui/dashboard.html",
                "host_capabilities": [
                    "theme_tokens",
                    "ui_feedback",
                    "notifications",
                    "navigation",
                    "context_read",
                    "composer_draft",
                    "events_subscribe",
                ],
                "network_origins": ["https://api.example.com"],
                "i18n": {"zh": {"title": "极光中心"}},
            },
        ],
    },
    application_setup=_application_setup,
    plugins=(),
    contributions=(
        ExtensionContribution(
            WORKBENCH_THEME,
            WorkbenchThemeContribution(
                id="aurora",
                title="Aurora Mint",
                description="Crisp northern-lights dark & light palette.",
                appearance="both",
                tokens={
                    "dark": {"--accent": "#5eead4", "--bg": "#0b1220", "--bg-1": "#111a2e"},
                    "light": {"--accent": "#0d9488", "--bg": "#f0fdfa", "--bg-1": "#ffffff"},
                },
                stylesheet="ui/theme.css",
                preview_swatches=("#0b1220", "#111a2e", "#5eead4", "#f0fdfa"),
                i18n={"zh": {"title": "极光薄荷", "description": "清爽深浅双色极光主题。"}},
            ),
        ),
        ExtensionContribution(
            WORKBENCH_SETTINGS_PAGE,
            WorkbenchSettingsPageContribution(
                id="preferences",
                title="Aurora Preferences",
                description="Configure Aurora digest, tone, and alert thresholds.",
                icon_name="sparkles",
                order=20,
                i18n={"zh": {"title": "极光偏好设置", "description": "配置极光摘要、色调与告警阈值。"}},
            ),
        ),
        ExtensionContribution(
            WORKBENCH_PAGE,
            WorkbenchPageContribution(
                id="hub",
                title="Aurora Hub",
                subtitle="Unified Deep UI & Notification Console",
                icon_name="sparkles",
                view="dashboard",
                order=40,
                i18n={"zh": {"title": "极光中心", "subtitle": "深度 UI 与统一通知控制台"}},
            ),
        ),
        ExtensionContribution(
            WORKBENCH_MENU_ITEM,
            WorkbenchMenuItemContribution(
                id="send-to-hub",
                location="message_actions",
                title="Send to Aurora Hub",
                action_kind="open_view",
                view="dashboard",
                view_mode="modal",
                icon_name="sparkles",
                i18n={"zh": {"title": "发送到极光中心"}},
            ),
        ),
        ExtensionContribution(
            WORKBENCH_COMPOSER_ITEM,
            WorkbenchComposerItemContribution(
                id="aurora-focus",
                kind="toggle",
                title="Aurora Focus",
                icon_name="sparkles",
                method="toggle_mode",
                i18n={"zh": {"title": "极光专注"}},
            ),
        ),
        ExtensionContribution(
            WORKBENCH_SHORTCUT,
            WorkbenchShortcutContribution(
                id="open-hub",
                title="Open Aurora Hub",
                description="Jump directly to the Aurora Hub full page.",
                keys=("mod", "shift", "A"),
                scope="global",
                action_kind="open_page",
                page_id="hub",
                i18n={"zh": {"title": "打开极光中心", "description": "快速跳转到极光中心页面。"}},
            ),
        ),
        ExtensionContribution(
            WORKBENCH_SEARCH_PRESENTER,
            WorkbenchSearchPresenterContribution(
                result_type="aurora_note",
                title="Aurora Notes",
                icon_name="sparkles",
                target_kind="plugin_page",
                page_id="hub",
                i18n={"zh": {"title": "极光笔记"}},
            ),
        ),
        ExtensionContribution(
            MARKDOWN_RENDERER,
            MarkdownRendererContribution(
                id="aurora-card",
                fence_languages=("aurora-card",),
                view="dashboard",
                title="Aurora Card",
                i18n={"zh": {"title": "极光卡片"}},
            ),
        ),
        ExtensionContribution(
            TOOL_RESULT_RENDERER,
            ToolResultRendererContribution(
                id="aurora-status",
                tool_names=("AuroraStatus",),
                view="dashboard",
                priority=120,
                title="Aurora Status",
                i18n={"zh": {"title": "极光状态"}},
            ),
        ),
        ExtensionContribution(
            MESSAGE_DECORATOR,
            MessageDecoratorContribution(
                id="aurora-tag",
                position="footer",
                roles=("assistant",),
                meta_key="aurora_verified",
                badge_label="Aurora Verified",
                tone="green",
                i18n={"zh": {"badge_label": "极光已验证"}},
            ),
        ),
        ExtensionContribution(
            WORKBENCH_SLASH_COMMAND,
            WorkbenchSlashCommandContribution(
                id="aurora",
                title="Aurora",
                description="Open Aurora Hub page",
                execution="client",
                client_action="open_page:hub",
                i18n={"zh": {"title": "极光中心", "description": "打开极光中心页面"}},
            ),
        ),
        ExtensionContribution(
            NOTIFICATION_CATEGORY,
            NotificationCategoryContribution(
                id="deployments",
                title="Deployments",
                icon_name="zap",
                tone="green",
                order=10,
                i18n={"zh": {"title": "部署动态"}},
            ),
        ),
        ExtensionContribution(
            NOTIFICATION_CHANNEL,
            NotificationChannelContribution(
                id="demo_sink",
                title="Aurora Demo Sink",
                handler=_deliver_demo_channel,
                i18n={"zh": {"title": "极光演示通道"}},
            ),
        ),
        ExtensionContribution(
            NOTIFICATION_INTERCEPTOR,
            NotificationInterceptorContribution(
                id="quiet_tagger",
                handler=_tag_interceptor,
                priority=50,
                title="Aurora Notification Tagger",
                i18n={"zh": {"title": "极光通知标记器"}},
            ),
        ),
        ExtensionContribution(
            WORKBENCH_UI_SLOT,
            WorkbenchUiSlotContribution(
                id="aurora-slots",
                entry="ui/slots.mjs",
                slots=("shell.overlay", "notification.panel.header", "sidebar.rail.bottom"),
                order=50,
                title="Aurora Native Slots",
                i18n={"zh": {"title": "极光原生插槽"}},
            ),
        ),
    ),
)
