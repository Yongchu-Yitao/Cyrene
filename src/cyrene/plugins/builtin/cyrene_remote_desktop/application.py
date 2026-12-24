"""Application composition for the Remote Desktop PluginPack."""

from __future__ import annotations

import base64
from typing import Any

from cyrene.plugins.context import PluginApplicationContext

from .routes import register_routes
from .service import RemoteDesktopService


def _object(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _sync_remote_desktop_island(
    service: RemoteDesktopService,
    island_handle: Any,
) -> None:
    if island_handle is None:
        return
    try:
        listing = service.list_sessions()
        sessions = [
            item
            for item in (listing.get("sessions") or [])
            if isinstance(item, dict)
            and str(item.get("state") or "") in {"connected", "connecting", "reconnecting"}
        ]
    except Exception:
        return
    if not sessions:
        island_handle.dismiss("remote_session")
        return
    primary = sessions[0]
    device_name = str(primary.get("device_name") or primary.get("title") or "Remote").strip()
    latency = primary.get("latency_ms")
    badge = f"{int(latency)}ms" if isinstance(latency, (int, float)) and latency > 0 else (
        f"+{len(sessions) - 1}" if len(sessions) > 1 else ""
    )
    items = [
        {
            "id": str(item.get("session_id") or ""),
            "title": str(item.get("device_name") or item.get("title") or "Remote"),
            "subtitle": str(item.get("transport_kind") or item.get("state") or ""),
            "badge": str(item.get("state") or ""),
            "active": str(item.get("state") or "") == "connected",
        }
        for item in sessions[:6]
    ]
    metrics = [{"label": "Sessions", "value": str(len(sessions))}]
    if isinstance(latency, (int, float)) and latency > 0:
        metrics.append({"label": "Latency", "value": f"{int(latency)} ms"})
    island_handle.update(
        "remote_session",
        label=device_name,
        badge=badge,
        tone="green" if str(primary.get("state") or "") == "connected" else "amber",
        indicator="pulse" if str(primary.get("state") or "") == "connected" else "spinner",
        popover_data={
            "subtitle": device_name,
            "metrics": metrics,
            "items": items,
        },
        state={"session_id": str(primary.get("session_id") or "")},
    )


def _session_frontend_methods(
    service: RemoteDesktopService,
    island_handle: Any = None,
) -> dict[str, Any]:
    async def cards_list(arguments: Any, _metadata: Any) -> dict[str, Any]:
        return await service.cards()

    async def prepare(arguments: Any, _metadata: Any) -> dict[str, Any]:
        return await service.prepare(str(_object(arguments).get("device_id") or ""))

    async def connect(arguments: Any, _metadata: Any) -> dict[str, Any]:
        result = await service.connect(_object(arguments))
        _sync_remote_desktop_island(service, island_handle)
        return result

    async def reconnect(arguments: Any, _metadata: Any) -> dict[str, Any]:
        values = _object(arguments)
        result = await service.reconnect(
            str(values.get("session_id") or ""),
            dict(values.get("offer") or {}),
            dict(values.get("viewport") or {}),
        )
        _sync_remote_desktop_island(service, island_handle)
        return result

    async def disconnect(arguments: Any, _metadata: Any) -> dict[str, Any]:
        result = await service.disconnect(str(_object(arguments).get("session_id") or ""))
        _sync_remote_desktop_island(service, island_handle)
        return result

    async def disconnect_all(_arguments: Any, _metadata: Any) -> dict[str, Any]:
        listing = service.list_sessions()
        disconnected: list[str] = []
        for item in listing.get("sessions") or []:
            sid = str(item.get("session_id") or "") if isinstance(item, dict) else ""
            if sid:
                await service.disconnect(sid)
                disconnected.append(sid)
        _sync_remote_desktop_island(service, island_handle)
        return {"ok": True, "disconnected": disconnected}

    async def session_get(arguments: Any, _metadata: Any) -> dict[str, Any]:
        return service.get_session(str(_object(arguments).get("session_id") or ""))

    async def displays(arguments: Any, _metadata: Any) -> dict[str, Any]:
        return await service.displays(str(_object(arguments).get("session_id") or ""))

    async def display_select(arguments: Any, _metadata: Any) -> dict[str, Any]:
        values = _object(arguments)
        return await service.select_display(str(values.get("session_id") or ""), str(values.get("display_id") or ""))

    async def quality_set(arguments: Any, _metadata: Any) -> dict[str, Any]:
        values = _object(arguments)
        return await service.set_quality(
            str(values.get("session_id") or ""),
            str(values.get("quality_mode") or ""),
            device_id=str(values.get("device_id") or ""),
        )

    async def mode_set(arguments: Any, _metadata: Any) -> dict[str, Any]:
        values = _object(arguments)
        return await service.set_mode(
            str(values.get("session_id") or ""),
            str(values.get("mode") or ""),
            device_id=str(values.get("device_id") or ""),
        )

    async def microphone_set(arguments: Any, _metadata: Any) -> dict[str, Any]:
        values = _object(arguments)
        return await service.set_microphone(str(values.get("session_id") or ""), bool(values.get("enabled")))

    async def security_get(arguments: Any, _metadata: Any) -> dict[str, Any]:
        return await service.security_state(
            str(_object(arguments).get("session_id") or "")
        )

    async def credentials_request(arguments: Any, _metadata: Any) -> dict[str, Any]:
        return await service.request_credentials(str(_object(arguments).get("session_id") or ""))

    return {
        "remoteDesktop.cards.list": cards_list,
        "remoteDesktop.session.prepare": prepare,
        "remoteDesktop.session.connect": connect,
        "remoteDesktop.session.reconnect": reconnect,
        "remoteDesktop.session.disconnect": disconnect,
        "remoteDesktop.island.disconnectAll": disconnect_all,
        "remoteDesktop.session.get": session_get,
        "remoteDesktop.display.list": displays,
        "remoteDesktop.display.select": display_select,
        "remoteDesktop.mode.set": mode_set,
        "remoteDesktop.quality.set": quality_set,
        "remoteDesktop.microphone.set": microphone_set,
        "remoteDesktop.security.get": security_get,
        "remoteDesktop.credentials.request": credentials_request,
    }


def _clipboard_image_frontend_methods(service: RemoteDesktopService) -> dict[str, Any]:

    async def clipboard_image_send(arguments: Any, _metadata: Any) -> dict[str, Any]:
        values = _object(arguments)
        encoded = str(values.get("png_base64") or "")
        if not encoded or len(encoded) > 48 * 1024 * 1024:
            raise ValueError("desktop clipboard image payload is invalid")
        try:
            raw = base64.b64decode(encoded, validate=True)
        except Exception as exc:
            raise ValueError("desktop clipboard image payload is invalid") from exc
        return await service.send_clipboard_image(
            str(values.get("session_id") or ""),
            raw,
        )

    async def clipboard_image_receive(arguments: Any, _metadata: Any) -> dict[str, Any]:
        values = _object(arguments)
        return await service.receive_clipboard_image(
            str(values.get("session_id") or ""),
            str(values.get("offer_id") or ""),
            expected_size=max(0, int(values.get("size") or 0)),
            expected_sha256=str(values.get("sha256") or ""),
        )

    return {
        "remoteDesktop.clipboard.image.send": clipboard_image_send,
        "remoteDesktop.clipboard.image.receive": clipboard_image_receive,
    }


def _clipboard_file_frontend_methods(service: RemoteDesktopService) -> dict[str, Any]:

    async def clipboard_files_send(arguments: Any, _metadata: Any) -> dict[str, Any]:
        values = _object(arguments)
        raw_entries = values.get("entries") if isinstance(values.get("entries"), list) else []
        if not raw_entries or len(raw_entries) > 512:
            raise ValueError("desktop clipboard file manifest is invalid")
        entries: list[dict[str, Any]] = []
        encoded_total = 0
        for raw in raw_entries:
            if not isinstance(raw, dict):
                raise ValueError("desktop clipboard file manifest is invalid")
            encoded = str(raw.get("content_base64") or "")
            encoded_total += len(encoded)
            if encoded_total > 90 * 1024 * 1024:
                raise ValueError("desktop clipboard file payload is too large")
            try:
                data = base64.b64decode(encoded, validate=True)
            except Exception as exc:
                raise ValueError("desktop clipboard file payload is invalid") from exc
            entries.append(
                {
                    "relative_path": str(raw.get("relative_path") or ""),
                    "data": data,
                }
            )
        return await service.send_clipboard_files(
            str(values.get("session_id") or ""),
            entries,
        )

    async def clipboard_files_upload_begin(arguments: Any, _metadata: Any) -> dict[str, Any]:
        values = _object(arguments)
        entries = values.get("entries") if isinstance(values.get("entries"), list) else []
        return service.begin_local_clipboard_files(
            str(values.get("session_id") or ""), entries
        )

    async def clipboard_files_upload_chunk(arguments: Any, _metadata: Any) -> dict[str, Any]:
        values = _object(arguments)
        encoded = str(values.get("content_base64") or "")
        if not encoded or len(encoded) > 384 * 1024:
            raise ValueError("desktop clipboard file chunk is invalid")
        try:
            raw = base64.b64decode(encoded, validate=True)
        except Exception as exc:
            raise ValueError("desktop clipboard file chunk is invalid") from exc
        return service.append_local_clipboard_file(
            str(values.get("upload_id") or ""),
            str(values.get("relative_path") or ""),
            int(values.get("offset") or 0),
            raw,
            str(values.get("chunk_sha256") or ""),
        )

    async def clipboard_files_upload_commit(arguments: Any, _metadata: Any) -> dict[str, Any]:
        return await service.commit_local_clipboard_files(
            str(_object(arguments).get("upload_id") or "")
        )

    async def clipboard_files_upload_abort(arguments: Any, _metadata: Any) -> dict[str, Any]:
        return service.abort_local_clipboard_files(
            str(_object(arguments).get("upload_id") or "")
        )

    async def clipboard_files_receive(arguments: Any, _metadata: Any) -> dict[str, Any]:
        values = _object(arguments)
        return await service.receive_clipboard_files(
            str(values.get("session_id") or ""),
            str(values.get("offer_id") or ""),
        )

    return {
        "remoteDesktop.clipboard.files.send": clipboard_files_send,
        "remoteDesktop.clipboard.files.upload.begin": clipboard_files_upload_begin,
        "remoteDesktop.clipboard.files.upload.chunk": clipboard_files_upload_chunk,
        "remoteDesktop.clipboard.files.upload.commit": clipboard_files_upload_commit,
        "remoteDesktop.clipboard.files.upload.abort": clipboard_files_upload_abort,
        "remoteDesktop.clipboard.files.receive": clipboard_files_receive,
    }


def _observation_frontend_methods(service: RemoteDesktopService) -> dict[str, Any]:

    async def observations(arguments: Any, _metadata: Any) -> dict[str, Any]:
        return await service.pending_observations(str(_object(arguments).get("session_id") or ""))

    async def observation_submit(arguments: Any, _metadata: Any) -> dict[str, Any]:
        values = _object(arguments)
        encoded = str(values.get("png_base64") or "")
        if len(encoded) > 24 * 1024 * 1024:
            raise ValueError("desktop snapshot payload is too large")
        try:
            raw = base64.b64decode(encoded, validate=True)
        except Exception as exc:
            raise ValueError("desktop snapshot payload is invalid") from exc
        return await service.submit_observation_frame(
            str(values.get("observation_id") or ""),
            raw,
        )

    async def layout_project(arguments: Any, _metadata: Any) -> dict[str, Any]:
        return await service.project_layout(_object(arguments))

    async def diagnostics(arguments: Any, _metadata: Any) -> dict[str, Any]:
        return await service.diagnostics(str(_object(arguments).get("device_id") or ""))

    return {
        "remoteDesktop.observations.list": observations,
        "remoteDesktop.observation.submit": observation_submit,
        "remoteDesktop.layout.project": layout_project,
        "remoteDesktop.diagnostics": diagnostics,
    }


def setup_application(context: PluginApplicationContext) -> None:
    remote = context.services.get("remote")
    if remote is None:
        raise RuntimeError("cyrene_remote_desktop requires the cyrene_remote PluginPack")
    service = RemoteDesktopService(
        context.db_path,
        context.data_directory,
        remote_service=remote,
    )
    context.provide("remote_desktop", service)
    context.expose_frontend("remote_desktop")
    register_routes(context.router, service)
    methods = {
        **_session_frontend_methods(service, context.topbar_island),
        **_clipboard_image_frontend_methods(service),
        **_clipboard_file_frontend_methods(service),
        **_observation_frontend_methods(service),
    }
    for name, handler in methods.items():
        context.provide_frontend_method(name, handler)

    context.on_startup(service.start)
    context.on_shutdown(service.stop)


__all__ = ["setup_application"]
