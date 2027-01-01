"""FastAPI app factory and WebBot adapter for the scheduler."""

import asyncio
import gc
import gzip
import logging
import os
import re
import time
import zlib
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from cyrene.platform.dynamic_executor import DynamicThreadPoolExecutor

import uvicorn
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from cyrene.config import DATA_DIR, WEB_PORT


_HASHED_QUERY_VERSION_RE = re.compile(rb"(?:^|&)v=[^&]*-[0-9a-f]{8,}(?:&|$)")


class NoCacheStaticFiles(StaticFiles):
    """Static assets without explicit cache headers fall back to Chromium's
    heuristic caching, which made Electron renderers keep stale JSX builds
    after `npm run build` (the index.html ?v= query never changes). Force
    revalidation on unhashed assets while allowing immutable caching on
    content-hashed build chunks and version-hashed asset queries."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await super().__call__(scope, receive, send)

    def file_response(
        self,
        full_path: str,
        stat_result: Any,
        scope: Scope,
        status_code: int = 200,
    ) -> Response:
        response = super().file_response(full_path, stat_result, scope, status_code)
        normalized_path = str(full_path).replace("\\", "/")
        query = scope.get("query_string") or b""
        if (
            "/compiled/chunks/" in normalized_path
            or "/katex/fonts/" in normalized_path
            or _HASHED_QUERY_VERSION_RE.search(query)
        ):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            response.headers["Cache-Control"] = "no-cache"
        return response


logger = logging.getLogger(__name__)

_STATIC_DIR = Path(__file__).parent / "static"

_GZIP_MIN_BYTES = 512
_GZIP_SKIP_CONTENT_TYPES = (
    "text/event-stream",
    "application/x-ndjson",
    "image/",
    "audio/",
    "video/",
    "font/",
    "application/zip",
    "application/gzip",
)


class _SelectiveGZipMiddleware:
    """Compress eligible HTTP bodies >= 512 B without buffering SSE/NDJSON streams."""

    def __init__(self, app: ASGIApp, minimum_size: int = _GZIP_MIN_BYTES) -> None:
        self.app = app
        self.minimum_size = minimum_size

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        client_host = (scope.get("client") or ("", 0))[0]
        if client_host in {"127.0.0.1", "::1"} and str(scope.get("path") or "").startswith("/static/"):
            # Loopback transfers happen in kernel memory (>10 GB/s); skipping
            # dynamic Python gzip + Chromium gunzip on large static bundles
            # lowers both startup latency and CPU usage.
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        if "gzip" not in headers.get("accept-encoding", "").lower():
            await self.app(scope, receive, send)
            return

        start_message: Message | None = None
        passthrough = False
        compressor: Any = None

        async def send_wrapper(message: Message) -> None:
            nonlocal start_message, passthrough, compressor
            msg_type = message["type"]
            if msg_type == "http.response.start":
                status = int(message.get("status", 200))
                resp_headers = Headers(raw=message.get("headers") or [])
                content_type = resp_headers.get("content-type", "").split(";", 1)[0].strip().lower()
                content_encoding = resp_headers.get("content-encoding", "").strip()
                content_length = resp_headers.get("content-length", "").strip()
                known_small = content_length.isdigit() and int(content_length) < self.minimum_size
                if (
                    status < 200
                    or status in (204, 304)
                    or content_encoding
                    or known_small
                    or any(content_type.startswith(prefix) for prefix in _GZIP_SKIP_CONTENT_TYPES)
                ):
                    passthrough = True
                    await send(message)
                    return
                start_message = message
                return

            if msg_type != "http.response.body" or passthrough:
                await send(message)
                return

            body = message.get("body") or b""
            more_body = bool(message.get("more_body", False))

            if start_message is not None:
                pending_start = start_message
                start_message = None
                if not more_body:
                    if len(body) < self.minimum_size:
                        await send(pending_start)
                        await send(message)
                        return
                    if len(body) >= 65536:
                        compressed = await asyncio.to_thread(gzip.compress, body, 1)
                    else:
                        compressed = gzip.compress(body, compresslevel=1)
                    if len(compressed) >= len(body):
                        await send(pending_start)
                        await send(message)
                        return
                    out_headers = MutableHeaders(raw=list(pending_start.get("headers") or []))
                    out_headers["content-encoding"] = "gzip"
                    out_headers["content-length"] = str(len(compressed))
                    out_headers.add_vary_header("Accept-Encoding")
                    pending_start = {**pending_start, "headers": out_headers.raw}
                    await send(pending_start)
                    await send({"type": "http.response.body", "body": compressed, "more_body": False})
                    return

                compressor = zlib.compressobj(1, zlib.DEFLATED, zlib.MAX_WBITS | 16)
                out_headers = MutableHeaders(raw=list(pending_start.get("headers") or []))
                if "content-length" in out_headers:
                    del out_headers["content-length"]
                out_headers["content-encoding"] = "gzip"
                out_headers.add_vary_header("Accept-Encoding")
                pending_start = {**pending_start, "headers": out_headers.raw}
                await send(pending_start)
                chunk = compressor.compress(body) + compressor.flush(zlib.Z_SYNC_FLUSH)
                await send({"type": "http.response.body", "body": chunk, "more_body": True})
                return

            chunk = compressor.compress(body) if body else b""
            if more_body:
                if chunk:
                    await send({"type": "http.response.body", "body": chunk, "more_body": True})
            else:
                chunk += compressor.flush(zlib.Z_FINISH)
                await send({"type": "http.response.body", "body": chunk, "more_body": False})

        await self.app(scope, receive, send_wrapper)


def _configure_app(app: FastAPI, middleware: Any, register_routes: Any, bot: Any, db_path: str, instance_id: str) -> None:
    app.add_middleware(middleware)
    app.add_middleware(_SelectiveGZipMiddleware)
    app.state.instance_id = instance_id
    app.state.ui_mode = "workbench"
    app.state.web_port = WEB_PORT
    app.mount("/static", NoCacheStaticFiles(directory=str(_STATIC_DIR)), name="static")
    register_routes(app, bot, db_path)


class WebBot:
    """Bot adapter for the scheduler in web-only mode.

    Implements send_message() so the scheduler, heartbeat, and steward
    can deliver proactive messages without a Telegram bot.
    """

    def __init__(self) -> None:
        self._pending: list[dict[str, Any]] = []

    async def send_message(self, chat_id: int, text: str) -> None:
        self._pending.append({
            "chat_id": chat_id,
            "text": text,
            "timestamp": datetime.now().isoformat(),
        })

    def pop_pending(self, chat_id: int) -> list[dict[str, Any]]:
        matched = [m for m in self._pending if m["chat_id"] == chat_id]
        self._pending = [m for m in self._pending if m["chat_id"] != chat_id]
        return matched


def _configure_io_executor() -> None:
    loop = asyncio.get_running_loop()
    workers = max(32, min(64, (os.cpu_count() or 4) * 4))
    loop.set_default_executor(
        DynamicThreadPoolExecutor(
            min_workers=4,
            max_workers=workers,
            idle_timeout=60.0,
            thread_name_prefix="cyrene-io",
        )
    )


def _trim_backend_memory_sync() -> None:
    """Release idle SQLite page caches and closed router stores back to the OS."""
    from cyrene.platform.persistence.sqlite_pool import trim_pooled_connections as trim_platform_sqlite
    from cyrene.workbench.chat.conversation_context_service import trim_cached_routers
    from cyrene.workbench.core_adapter.chat_runtime import trim_shared_context_routers
    from cyrene.workbench.persistence.schema import trim_pooled_connections as trim_workbench_sqlite

    trim_platform_sqlite()
    trim_workbench_sqlite()
    trim_cached_routers()
    trim_shared_context_routers()
    gc.collect()


async def _memory_maintenance_loop(interval_seconds: float = 120.0) -> None:
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            await asyncio.to_thread(_trim_backend_memory_sync)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.debug("Periodic memory maintenance skipped", exc_info=True)


def _cleanup_project_workspaces_best_effort() -> None:
    try:
        from cyrene.workbench.projects.project_repository import (
            cleanup_registered_project_workspaces,
        )

        cleanup_registered_project_workspaces()
    except Exception:
        logger.debug("Registered project workspace cleanup skipped", exc_info=True)


def create_app(
    bot: Any,
    db_path: str,
    instance_id: str = "",
    ui_mode: str = "workbench",
    *,
    enable_background_plugins: bool = False,
) -> FastAPI:
    app_started = time.perf_counter()
    from cyrene.workbench.http.registry import register_routes

    from cyrene.workbench.webui.auth import LocalAuthMiddleware

    @asynccontextmanager
    async def _lifespan(_app: FastAPI):
        _configure_io_executor()
        await plugin_application_host.startup()
        scheduler = getattr(_app.state, "plugin_background_scheduler", None)
        maintenance_task: asyncio.Task[None] | None = None
        try:
            if scheduler is not None:
                scheduler.start()
            await _start_workbench_chat_runs()
            _cleanup_project_workspaces_best_effort()
            maintenance_task = asyncio.create_task(_memory_maintenance_loop())
            yield
        finally:
            if maintenance_task is not None:
                maintenance_task.cancel()
                try:
                    await maintenance_task
                except asyncio.CancelledError:
                    pass
            doctor = getattr(_app.state, "doctor_service", None)
            if doctor is not None:
                await doctor.close()
            # Stop background task dispatchers before marking ConversationRuntime
            # shutting down so cancelled runs cannot trigger a notification retry storm.
            session_management = plugin_application_host.service("session_management")
            if session_management is not None and callable(getattr(session_management, "stop", None)):
                try:
                    async with asyncio.timeout(5.0):
                        await session_management.stop()
                except Exception:
                    logger.exception("Failed to stop session_management before draining native runs")
            # Drain native Agent/Chat work while Plugin services and their
            # model/provider ports are still available.
            await _shutdown_native_runs()
            if scheduler is not None and scheduler.running:
                scheduler.shutdown(wait=False)
            await plugin_application_host.shutdown()
            from cyrene.plugins import application_plugin_scope, set_application_plugin_scope

            if application_plugin_scope() is plugin_application_host:
                set_application_plugin_scope(None)

    app = FastAPI(title="Cyrene", lifespan=_lifespan)
    from cyrene.plugins import PluginApplicationHost, set_application_plugin_scope

    plugin_application_host = PluginApplicationHost.load_user_plugins(
        app=app,
        bot=bot,
        db_path=db_path,
        data_directory=DATA_DIR,
    )
    from cyrene.platform.startup_progress import report_startup_progress
    report_startup_progress("backend_services")
    app.state.plugin_application_host = plugin_application_host
    set_application_plugin_scope(plugin_application_host)
    # ``ui_mode`` remains in the Python call signature for historical callers,
    # but Workbench is now the only served UI.
    _configure_app(app, LocalAuthMiddleware, register_routes, bot, db_path, instance_id)
    logger.info("Workbench initialization app_configured elapsed_ms=%.1f", (time.perf_counter() - app_started) * 1000)
    if enable_background_plugins:
        from cyrene.plugins.background import setup_background_plugin_scheduler

        # Build the clock only after register_routes attached the authoritative
        # Plugin host, then start it inside the lifespan after pack startup.
        app.state.plugin_background_scheduler = setup_background_plugin_scheduler(
            str(db_path)
        )

    async def _start_workbench_chat_runs() -> None:
        from cyrene.workbench.chat.chat_runs import startup_chat_runs

        await asyncio.to_thread(startup_chat_runs, db_path)

    async def _shutdown_native_runs() -> None:
        from cyrene.platform.task_lifecycle import TaskShutdownTimeout

        try:
            from cyrene.workbench.chat.chat_runs import shutdown_chat_runs
            from cyrene.workbench.chat.chat_service import shutdown_chat_services

            try:
                await shutdown_chat_runs()
            except TaskShutdownTimeout:
                raise
            except BaseException:
                await shutdown_chat_services()
                raise
            else:
                await shutdown_chat_services()
        except TaskShutdownTimeout:
            # Live operation owners still need their Plugin services and
            # stores. Do not pretend teardown succeeded and close underneath.
            raise
        except Exception:
            logger.warning("Workbench chat run shutdown failed", exc_info=True)

        # Cancel and await all agent/telemetry/indexing work while the event loop
        # and SQLite worker threads are still alive.
        try:
            from cyrene.platform.lifecycle import shutdown_background_work

            await shutdown_background_work()
        except Exception:
            logger.warning("Runtime cleanup during shutdown failed", exc_info=True)

    return app


async def run_web(bot: Any, db_path: str, port: int = WEB_PORT, instance_id: str = "", ui_mode: str = "workbench") -> None:
    app = create_app(
        bot,
        db_path,
        instance_id=instance_id,
        ui_mode=ui_mode,
        enable_background_plugins=True,
    )
    app.state.web_port = int(port)
    requested_host = os.environ.get("CYRENE_WEB_HOST", "").strip() or "127.0.0.1"
    if requested_host not in {"127.0.0.1", "localhost", "::1"} and not os.environ.get("CYRENE_AUTH_TOKEN", "").strip():
        logger.warning(
            "Ignoring non-loopback CYRENE_WEB_HOST=%r because CYRENE_AUTH_TOKEN is unset; binding 127.0.0.1",
            requested_host,
        )
        host = "127.0.0.1"
    else:
        host = requested_host
    config = uvicorn.Config(app, host=host, port=port, log_level="info", loop="asyncio")
    server = uvicorn.Server(config)
    app.state.request_shutdown = lambda: setattr(server, "should_exit", True)
    logger.info("Web UI at http://%s:%d", host, port)
    await server.serve()
