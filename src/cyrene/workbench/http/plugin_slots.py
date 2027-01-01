"""Trusted UI module assets and slot diagnostic reports."""

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse

from cyrene.core.plugin import PluginRegistryError
from cyrene.plugins import PluginApplicationHost
from cyrene.plugins.asset_paths import esm_revision
from cyrene.plugins.slot_diagnostics import record_slot_diagnostic
from cyrene.workbench.http.errors import localized_error_response


def register_plugin_slot_routes(router: APIRouter, host: PluginApplicationHost) -> None:
    @router.get("/api/plugins/packs/{pack_id}/esm-v/{revision}/{asset_path:path}")
    @router.get("/api/plugins/packs/{pack_id}/esm/{asset_path:path}")
    async def api_plugin_esm_asset(pack_id: str, asset_path: str, revision: str = ""):
        try:
            target = host.frontend_esm_path(pack_id, asset_path)
            if revision and revision != esm_revision(host.registry.pack_source(pack_id)):
                raise PluginRegistryError("Stale slot revision")
        except PermissionError:
            return localized_error_response(
                "This plugin pack is not trusted to run elevated UI slot modules.",
                "该插件包未获授权运行高级 UI 插槽模块。",
                403,
                "plugin_ui_slot_untrusted",
            )
        except (OSError, PluginRegistryError, ValueError):
            return localized_error_response(
                "Plugin ESM module not found.",
                "未找到插件 ESM 模块。",
                404,
                "plugin_esm_asset_not_found",
            )
        return FileResponse(
            target,
            media_type="application/javascript; charset=utf-8",
            headers={"Cache-Control": "no-cache"},
        )

    @router.post("/api/plugins/packs/{pack_id}/slot-diagnostics")
    async def api_report_plugin_slot_diagnostics(pack_id: str, request: Request):
        pack = next(
            (item for item in host.registry.list_packs() if item.id == pack_id),
            None,
        )
        if pack is None:
            return localized_error_response(
                "Plugin pack not found.",
                "未找到插件包。",
                404,
                "plugin_pack_not_found",
            )
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError("diagnostic payload must be a JSON object")
        except (TypeError, ValueError):
            return localized_error_response(
                "Invalid plugin slot diagnostic payload.",
                "插件槽位诊断数据格式无效。",
                400,
                "plugin_slot_diagnostic_invalid",
            )
        if body.get("revision") and body["revision"] != esm_revision(host.registry.pack_source(pack_id)):
            return {"ok": True, "ignored": True}
        record = record_slot_diagnostic(pack_id, body)
        return {"ok": True, "diagnostic": record}
