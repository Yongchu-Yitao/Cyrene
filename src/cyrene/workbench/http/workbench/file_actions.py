"""Unified file resolution, forced download, and local OS action routes."""

from __future__ import annotations

import asyncio
import json
import logging
import mimetypes
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlencode, urlparse

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse

from cyrene.config import DATA_DIR, WORKSPACE_DIR
from cyrene.platform.attachments import EXPORTS_DIR, UPLOADS_DIR
from cyrene.workbench.chat.chat_attachment_service import (
    ChatAttachmentError,
    ChatAttachmentService,
)
from cyrene.workbench.http.errors import localized_error_response
from cyrene.workbench.http.workbench.chat_routes.context import ChatRouteContext
from cyrene.workbench.projects.project_files import ProjectFileError, ProjectFileService

logger = logging.getLogger(__name__)

_ALLOWED_URL_SCHEMES = frozenset({"http", "https", "mailto"})
_JUNK_APP_PATTERNS = (
    re.compile(r"/\.cache/", re.IGNORECASE),
    re.compile(r"/updates/", re.IGNORECASE),
    re.compile(r"/\.playwright-browsers/", re.IGNORECASE),
    re.compile(r"/\.local-chromium/", re.IGNORECASE),
    re.compile(r"/node_modules/", re.IGNORECASE),
    re.compile(r"/Contents/Frameworks/", re.IGNORECASE),
    re.compile(r"/Contents/Helpers/", re.IGNORECASE),
)

_MACOS_JXA_LIST_APPS = "\n".join(
    (
        'ObjC.import("AppKit");',
        "function run(argv) {",
        '  var kind = String(argv[0] || "file");',
        '  var value = String(argv[1] || "");',
        '  if (!value) return JSON.stringify({ defaultApp: "", apps: [] });',
        '  var url = kind === "url" ? $.NSURL.URLWithString(value) : $.NSURL.fileURLWithPath(value);',
        '  if (!url) return JSON.stringify({ defaultApp: "", apps: [] });',
        "  var ws = $.NSWorkspace.sharedWorkspace;",
        "  var fm = $.NSFileManager.defaultManager;",
        "  var defUrl = ws.URLForApplicationToOpenURL(url);",
        "  var urls = ws.URLsForApplicationsToOpenURL(url);",
        '  var defaultApp = defUrl ? String(ObjC.unwrap(defUrl.path) || "") : "";',
        "  var apps = [];",
        "  if (urls) {",
        "    for (var i = 0; i < urls.count; i += 1) {",
        "      var item = urls.objectAtIndex(i);",
        '      var appPath = String(ObjC.unwrap(item.path) || "");',
        "      if (!appPath) continue;",
        '      var name = String(ObjC.unwrap(fm.displayNameAtPath(appPath)) || "");',
        "      apps.push({ name: name, path: appPath });",
        "    }",
        "  }",
        "  return JSON.stringify({ defaultApp: defaultApp, apps: apps });",
        "}",
    )
)


@dataclass(slots=True)
class ResolvedFileTarget:
    path: Path
    name: str
    download_url: str
    exists: bool
    is_directory: bool


def _is_safe_external_url(raw: str) -> bool:
    text = str(raw or "").strip()
    if not text:
        return False
    parsed = urlparse(text)
    scheme = parsed.scheme.lower()
    if scheme not in _ALLOWED_URL_SCHEMES:
        return False
    if scheme in {"http", "https"}:
        return bool(parsed.netloc)
    return bool(parsed.path)


def _append_query_flag(url: str, key: str, value: str) -> str:
    sep = "&" if "?" in url else "?"
    return f"{url}{sep}{urlencode({key: value})}"


def _encode_rel_path(rel_path: str) -> str:
    parts = [segment for segment in str(rel_path or "").replace("\\", "/").split("/") if segment]
    return "/".join(quote(segment, safe="") for segment in parts)


def _is_within(candidate: Path, root: Path) -> bool:
    try:
        candidate.relative_to(root)
        return True
    except ValueError:
        return False


def _platform_name() -> str:
    if sys.platform == "darwin":
        return "darwin"
    if sys.platform.startswith("win"):
        return "win32"
    return "linux"


def _app_priority(app_path: str, is_default: bool) -> int:
    if is_default:
        return 0
    normalized = str(app_path or "").replace("\\", "/")
    home = str(Path.home()).replace("\\", "/")
    if normalized.startswith("/Applications/"):
        return 1
    if normalized.startswith(
        ("/System/Applications/", "/System/Volumes/Preboot/Cryptexes/App/System/Applications/")
    ):
        return 2
    if normalized.startswith(f"{home}/Applications/"):
        return 3
    if normalized.startswith("/System/Library/CoreServices/"):
        return 4
    return 5


def _normalize_macos_apps(
    raw_apps: list[dict[str, Any]], default_app: str, limit: int = 14
) -> list[dict[str, Any]]:
    by_name: dict[str, tuple[int, dict[str, Any]]] = {}
    default_norm = str(default_app or "").strip()
    for item in raw_apps:
        app_path = str(item.get("path") or "").strip()
        if not app_path:
            continue
        is_default = bool(default_norm and app_path == default_norm)
        normalized_path = app_path.replace("\\", "/")
        if not is_default and any(p.search(normalized_path) for p in _JUNK_APP_PATTERNS):
            continue
        raw_name = str(item.get("name") or Path(app_path).stem).strip()
        display_name = re.sub(r"\.app$", "", raw_name, flags=re.IGNORECASE) or Path(app_path).stem
        key = display_name.casefold()
        priority = _app_priority(app_path, is_default)
        existing = by_name.get(key)
        if existing is None or priority < existing[0]:
            by_name[key] = (
                priority,
                {
                    "name": display_name,
                    "path": app_path,
                    "isDefault": is_default,
                    "icon": "",
                },
            )
    ordered = sorted(
        by_name.values(),
        key=lambda entry: (entry[0], entry[1]["name"].casefold()),
    )
    return [entry[1] for entry in ordered[:limit]]


_MACOS_APP_ICON_CACHE: dict[str, str] = {}
_MACOS_APP_ICON_CACHE_MAX = 128

_MACOS_JXA_RENDER_ICONS = "\n".join(
    (
        'ObjC.import("AppKit");',
        "function renderIcon(ws, appPath) {",
        "  try {",
        "    var img = ws.iconForFile(appPath);",
        '    if (!img) return "";',
        "    var px = 32;",
        "    var rep = $.NSBitmapImageRep.alloc.initWithBitmapDataPlanesPixelsWidePixelsHighBitsPerSampleSamplesPerPixelHasAlphaIsPlanarColorSpaceNameBytesPerRowBitsPerPixel(",
        "      null, px, px, 8, 4, true, false, $.NSCalibratedRGBColorSpace, 0, 0",
        "    );",
        '    if (!rep) return "";',
        "    rep.size = $.NSMakeSize(px, px);",
        "    $.NSGraphicsContext.saveGraphicsState;",
        "    var ctx = $.NSGraphicsContext.graphicsContextWithBitmapImageRep(rep);",
        "    $.NSGraphicsContext.setCurrentContext(ctx);",
        "    img.drawInRectFromRectOperationFraction($.NSMakeRect(0, 0, px, px), $.NSZeroRect, $.NSCompositingOperationSourceOver, 1.0);",
        "    ctx.flushGraphics;",
        "    $.NSGraphicsContext.restoreGraphicsState;",
        "    var png = rep.representationUsingTypeProperties($.NSBitmapImageFileTypePNG, $({}));",
        '    return png ? "data:image/png;base64," + String(ObjC.unwrap(png.base64EncodedStringWithOptions(0)) || "") : "";',
        '  } catch (e) { return ""; }',
        "}",
        "function run(argv) {",
        "  var ws = $.NSWorkspace.sharedWorkspace;",
        "  var icons = {};",
        "  for (var i = 0; i < argv.length; i += 1) {",
        '    var p = String(argv[i] || "");',
        "    if (p) icons[p] = renderIcon(ws, p);",
        "  }",
        "  return JSON.stringify(icons);",
        "}",
    )
)


def _attach_macos_icons(apps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    missing = [
        item["path"]
        for item in apps
        if item.get("path") and item["path"] not in _MACOS_APP_ICON_CACHE
    ]
    if missing:
        try:
            completed = subprocess.run(
                ["osascript", "-l", "JavaScript", "-e", _MACOS_JXA_RENDER_ICONS, *missing],
                capture_output=True,
                text=True,
                timeout=6,
                check=False,
            )
            parsed = json.loads(completed.stdout or "{}") if completed.returncode == 0 else {}
            if isinstance(parsed, dict):
                for app_path in missing:
                    data_url = str(parsed.get(app_path) or "")
                    if data_url.startswith("data:image/png;base64,"):
                        if len(_MACOS_APP_ICON_CACHE) >= _MACOS_APP_ICON_CACHE_MAX:
                            _MACOS_APP_ICON_CACHE.pop(next(iter(_MACOS_APP_ICON_CACHE)), None)
                        _MACOS_APP_ICON_CACHE[app_path] = data_url
        except Exception:
            pass
    for item in apps:
        app_path = str(item.get("path") or "")
        if app_path in _MACOS_APP_ICON_CACHE:
            item["icon"] = _MACOS_APP_ICON_CACHE[app_path]
    return apps


def _list_macos_apps_sync(kind: str, target: str) -> dict[str, Any]:
    if sys.platform != "darwin":
        return {
            "ok": True,
            "platform": _platform_name(),
            "defaultApp": "",
            "apps": [],
            "canChooseApp": False,
            "nativeDialog": False,
        }
    try:
        completed = subprocess.run(
            ["osascript", "-l", "JavaScript", "-e", _MACOS_JXA_LIST_APPS, kind, target],
            capture_output=True,
            text=True,
            timeout=6,
            check=False,
        )
        payload = json.loads(completed.stdout or "{}") if completed.returncode == 0 else {}
    except Exception:
        payload = {}
    default_app = str(payload.get("defaultApp") or "")
    raw_apps = payload.get("apps") if isinstance(payload.get("apps"), list) else []
    apps = _attach_macos_icons(_normalize_macos_apps(raw_apps, default_app))
    return {
        "ok": True,
        "platform": "darwin",
        "defaultApp": default_app,
        "apps": apps,
        "canChooseApp": False,
        "nativeDialog": False,
    }


def _launch_os_open(target: str) -> None:
    if sys.platform == "darwin":
        subprocess.Popen(
            ["open", target],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    elif sys.platform.startswith("win"):
        os.startfile(target)  # type: ignore[attr-defined]
    else:
        subprocess.Popen(
            ["xdg-open", target],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


def _launch_os_reveal(target: Path) -> None:
    if sys.platform == "darwin":
        subprocess.Popen(
            ["open", "-R", str(target)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    elif sys.platform.startswith("win"):
        if target.is_dir():
            subprocess.Popen(
                ["explorer", str(target)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            subprocess.Popen(
                ["explorer", f"/select,{target}"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
    else:
        folder = str(target if target.is_dir() else target.parent)
        subprocess.Popen(
            ["xdg-open", folder],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


def _launch_os_open_with(target: str, app_path: str) -> None:
    if sys.platform == "darwin":
        subprocess.Popen(
            ["open", "-a", app_path, target],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    else:
        subprocess.Popen(
            [app_path, target],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


class WorkbenchFileResolver:
    """Safely resolves any Cyrene UI file descriptor to a local path inside allowed roots."""

    def __init__(
        self,
        chat_context: ChatRouteContext,
        project_files: ProjectFileService,
    ) -> None:
        self._chat_context = chat_context
        self._project_files = project_files
        self._attachments = ChatAttachmentService(
            uploads_dir=UPLOADS_DIR,
            exports_dir=EXPORTS_DIR,
        )

    def _allowed_roots(self) -> list[Path]:
        roots: list[Path] = []
        for candidate in (WORKSPACE_DIR, UPLOADS_DIR, EXPORTS_DIR, DATA_DIR):
            try:
                resolved = Path(candidate).expanduser().resolve()
                if resolved not in roots:
                    roots.append(resolved)
            except OSError:
                continue
        runtime = self._chat_context.runtime()
        try:
            store = runtime.read_store()
            projects = store.get("projects") if isinstance(store, dict) else []
            for project in projects or []:
                if not isinstance(project, dict):
                    continue
                ws = runtime.resolve_workspace_dir(project)
                resolved = Path(ws).expanduser().resolve()
                if resolved not in roots:
                    roots.append(resolved)
        except Exception:
            pass
        return roots

    async def _resolve_chat_workspace(self, chat_id: str) -> tuple[Path | None, str]:
        if not chat_id:
            return None, ""
        payload = await asyncio.to_thread(self._chat_context.service.repository.read)
        chat = self._chat_context.service.repository.find(payload, chat_id)
        if not chat:
            return None, ""
        project_id = str(chat.get("projectId") or "")
        runtime = self._chat_context.runtime()
        store = await asyncio.to_thread(runtime.read_store)
        project = runtime.find_project(store, project_id) if project_id else None
        if not project:
            override = str(chat.get("workspaceOverride") or "").strip()
            if override:
                return Path(override).expanduser().resolve(), project_id
            return None, project_id
        ws = self._chat_context.service.resolve_chat_workspace_dir(
            chat, project, runtime.resolve_workspace_dir
        )
        return Path(ws).expanduser().resolve(), project_id

    async def _resolve_project_workspace(self, project_id: str) -> Path | None:
        if not project_id:
            return None
        try:
            project = self._project_files._project(project_id)
            return await self._project_files._workspace_root_async(project)
        except ProjectFileError:
            return None

    async def _resolve_by_url(
        self, raw_url: str, fallback_name: str
    ) -> ResolvedFileTarget | None:
        parsed = urlparse(raw_url)
        path_str = unquote(parsed.path or "")
        query = parse_qs(parsed.query or "")

        if path_str.startswith("/api/workbench/uploads/"):
            att_id = path_str[len("/api/workbench/uploads/") :].strip("/")
            target = self._attachments.resolve_upload(att_id)
            name = Path(fallback_name or target.name).name or target.name
            dl = f"/api/workbench/uploads/{quote(att_id, safe='')}?{urlencode({'download': '1', 'name': name})}"
            return ResolvedFileTarget(target, name, dl, target.exists(), target.is_dir())

        if path_str.startswith("/api/workbench/exports/"):
            att_id = path_str[len("/api/workbench/exports/") :].strip("/")
            target = self._attachments.resolve_export(att_id)
            name = Path(fallback_name or target.name).name or target.name
            dl = f"/api/workbench/exports/{quote(att_id, safe='')}?{urlencode({'download': '1', 'name': name})}"
            return ResolvedFileTarget(target, name, dl, target.exists(), target.is_dir())

        project_match = re.match(r"^/api/projects/([^/]+)/files/content/(.+)$", path_str)
        if project_match:
            project_id = project_match.group(1)
            rel = project_match.group(2)
            root = await self._resolve_project_workspace(project_id)
            if root is None:
                return None
            target = (root / rel).resolve(strict=False)
            if not _is_within(target, root):
                return None
            name = Path(fallback_name or target.name).name or target.name
            dl = (
                ""
                if target.is_dir()
                else f"/api/projects/{quote(project_id, safe='')}/files/content/{_encode_rel_path(rel)}?download=1"
            )
            return ResolvedFileTarget(target, name, dl, target.exists(), target.is_dir())

        chat_match = re.match(r"^/api/workbench/chats/([^/]+)/files/(.+)$", path_str)
        if chat_match:
            chat_id = chat_match.group(1)
            rel = chat_match.group(2)
            root, _project_id = await self._resolve_chat_workspace(chat_id)
            if root is None:
                return None
            target = (root / rel).resolve(strict=False)
            if not _is_within(target, root):
                return None
            name = Path(fallback_name or target.name).name or target.name
            dl = (
                ""
                if target.is_dir()
                else f"/api/workbench/files/download?{urlencode({'chatId': chat_id, 'path': rel, 'name': name})}"
            )
            return ResolvedFileTarget(target, name, dl, target.exists(), target.is_dir())

        lib_att = re.match(
            r"^/api/workbench/library/items/([^/]+)/attachments/([^/]+)/raw$",
            path_str,
        )
        lib_item = re.match(r"^/api/workbench/library/items/([^/]+)/raw$", path_str)
        if lib_att or lib_item:
            knowledge = self._chat_context.knowledge
            if knowledge is None:
                return None
            workspace = (query.get("workspace") or [""])[0]
            item_id = lib_att.group(1) if lib_att else lib_item.group(1)
            attachment_id = lib_att.group(2) if lib_att else None
            resolved = await knowledge.raw(workspace, item_id, attachment_id)
            if not isinstance(resolved, dict) or not resolved.get("path"):
                return None
            target = Path(str(resolved["path"])).expanduser().resolve()
            name = Path(str(resolved.get("filename") or fallback_name or target.name)).name or target.name
            dl = _append_query_flag(raw_url, "download", "1")
            return ResolvedFileTarget(target, name, dl, target.exists(), target.is_dir())

        return None

    async def resolve(self, descriptor: dict[str, Any]) -> ResolvedFileTarget | None:
        raw_url = str(descriptor.get("url") or "").strip()
        raw_path = str(descriptor.get("path") or "").strip()
        project_id = str(
            descriptor.get("projectId")
            or descriptor.get("ownerProjectId")
            or descriptor.get("workspace")
            or ""
        ).strip()
        chat_id = str(
            descriptor.get("chatId") or descriptor.get("ownerSessionId") or ""
        ).strip()
        fallback_name = str(descriptor.get("name") or "").strip()

        if raw_url and raw_url.startswith("/"):
            try:
                by_url = await self._resolve_by_url(raw_url, fallback_name)
                if by_url is not None:
                    return by_url
            except ChatAttachmentError:
                return None

        source_kind = str(
            descriptor.get("sourceKind") or descriptor.get("source") or ""
        ).lower()
        lib_item_id = str(descriptor.get("libraryItemId") or "").strip()
        if source_kind in {"library", "knowledge"} and lib_item_id and project_id:
            knowledge = self._chat_context.knowledge
            if knowledge is not None:
                attachment_id = str(descriptor.get("attachmentId") or "").strip() or None
                resolved = await knowledge.raw(project_id, lib_item_id, attachment_id)
                if isinstance(resolved, dict) and resolved.get("path"):
                    target = Path(str(resolved["path"])).expanduser().resolve()
                    name = Path(str(resolved.get("filename") or fallback_name or target.name)).name
                    base_url = (
                        f"/api/workbench/library/items/{quote(lib_item_id, safe='')}/attachments/{quote(attachment_id, safe='')}/raw"
                        if attachment_id
                        else f"/api/workbench/library/items/{quote(lib_item_id, safe='')}/raw"
                    )
                    dl = f"{base_url}?{urlencode({'workspace': project_id, 'download': '1'})}"
                    return ResolvedFileTarget(target, name, dl, target.exists(), target.is_dir())

        if chat_id and raw_path:
            root, chat_project_id = await self._resolve_chat_workspace(chat_id)
            if root is not None:
                candidate = Path(raw_path).expanduser()
                target = (
                    candidate.resolve(strict=False)
                    if candidate.is_absolute()
                    else (root / raw_path.replace("\\", "/")).resolve(strict=False)
                )
                if _is_within(target, root):
                    rel = target.relative_to(root).as_posix()
                    name = Path(fallback_name or target.name).name or target.name
                    dl = (
                        ""
                        if target.is_dir()
                        else f"/api/workbench/files/download?{urlencode({'chatId': chat_id, 'path': rel, 'name': name})}"
                    )
                    return ResolvedFileTarget(target, name, dl, target.exists(), target.is_dir())
            if not project_id and chat_project_id:
                project_id = chat_project_id

        if project_id and raw_path:
            root = await self._resolve_project_workspace(project_id)
            if root is not None:
                candidate = Path(raw_path).expanduser()
                target = (
                    candidate.resolve(strict=False)
                    if candidate.is_absolute()
                    else (root / raw_path.replace("\\", "/")).resolve(strict=False)
                )
                if _is_within(target, root):
                    rel = target.relative_to(root).as_posix()
                    name = Path(fallback_name or target.name).name or target.name
                    dl = (
                        ""
                        if target.is_dir()
                        else f"/api/projects/{quote(project_id, safe='')}/files/content/{_encode_rel_path(rel)}?download=1"
                    )
                    return ResolvedFileTarget(target, name, dl, target.exists(), target.is_dir())

        if raw_path:
            candidate = Path(raw_path).expanduser()
            if candidate.is_absolute():
                resolved_abs = candidate.resolve(strict=False)
                roots = await asyncio.to_thread(self._allowed_roots)
                if any(_is_within(resolved_abs, root) for root in roots):
                    name = Path(fallback_name or resolved_abs.name).name or resolved_abs.name
                    dl = (
                        ""
                        if resolved_abs.is_dir()
                        else f"/api/workbench/files/download?{urlencode({'path': str(resolved_abs), 'name': name})}"
                    )
                    return ResolvedFileTarget(
                        resolved_abs,
                        name,
                        dl,
                        resolved_abs.exists(),
                        resolved_abs.is_dir(),
                    )
            else:
                ws_root = Path(WORKSPACE_DIR).expanduser().resolve()
                target = (ws_root / raw_path.replace("\\", "/")).resolve(strict=False)
                if _is_within(target, ws_root) and target.exists():
                    name = Path(fallback_name or target.name).name or target.name
                    dl = (
                        ""
                        if target.is_dir()
                        else f"/api/workbench/files/download?{urlencode({'path': str(target), 'name': name})}"
                    )
                    return ResolvedFileTarget(target, name, dl, True, target.is_dir())

        return None


def _read_json_body(raw: Any) -> dict[str, Any]:
    return raw if isinstance(raw, dict) else {}


def register_file_action_routes(
    router: APIRouter,
    chat_context: ChatRouteContext,
    project_files: ProjectFileService,
) -> None:
    resolver = WorkbenchFileResolver(chat_context, project_files)

    @router.post("/api/workbench/files/resolve")
    async def api_workbench_file_resolve(request: Request):
        try:
            body = _read_json_body(await request.json())
        except ValueError:
            return localized_error_response(
                "Invalid JSON body.", "请求正文不是有效的 JSON。", 400, "invalid_json"
            )
        resolved = await resolver.resolve(body)
        if resolved is None:
            return {
                "ok": False,
                "exists": False,
                "path": "",
                "displayPath": str(body.get("path") or ""),
                "name": str(body.get("name") or ""),
                "isDirectory": False,
                "downloadUrl": "",
                "platform": _platform_name(),
            }
        return {
            "ok": True,
            "exists": resolved.exists,
            "path": str(resolved.path),
            "displayPath": str(resolved.path),
            "name": resolved.name,
            "isDirectory": resolved.is_directory,
            "downloadUrl": resolved.download_url,
            "platform": _platform_name(),
        }

    @router.get("/api/workbench/files/download")
    async def api_workbench_file_download(
        url: str = "",
        path: str = "",
        projectId: str = "",
        chatId: str = "",
        name: str = "",
        sourceKind: str = "",
        libraryItemId: str = "",
        attachmentId: str = "",
    ):
        resolved = await resolver.resolve(
            {
                "url": url,
                "path": path,
                "projectId": projectId,
                "chatId": chatId,
                "name": name,
                "sourceKind": sourceKind,
                "libraryItemId": libraryItemId,
                "attachmentId": attachmentId,
            }
        )
        if resolved is None or not resolved.exists:
            return localized_error_response(
                "File not found.", "未找到文件。", 404, "file_not_found"
            )
        if resolved.is_directory:
            return localized_error_response(
                "Directories cannot be downloaded directly.",
                "无法直接下载文件夹。",
                400,
                "directory_not_downloadable",
            )
        filename = Path(name or resolved.name or resolved.path.name).name or resolved.path.name
        media_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        return FileResponse(
            resolved.path,
            filename=filename,
            media_type=media_type,
            content_disposition_type="attachment",
        )

    @router.post("/api/workbench/files/reveal")
    async def api_workbench_file_reveal(request: Request):
        try:
            body = _read_json_body(await request.json())
        except ValueError:
            return localized_error_response(
                "Invalid JSON body.", "请求正文不是有效的 JSON。", 400, "invalid_json"
            )
        resolved = await resolver.resolve(body)
        if resolved is None or not resolved.exists:
            return localized_error_response(
                "File no longer exists.", "文件已不存在。", 404, "file_not_found"
            )
        try:
            await asyncio.to_thread(_launch_os_reveal, resolved.path)
        except Exception:
            logger.warning("Failed to reveal %s", resolved.path, exc_info=True)
            return localized_error_response(
                "Could not reveal the file in its folder.",
                "无法在文件夹中显示此文件。",
                500,
                "reveal_failed",
            )
        return {"ok": True, "path": str(resolved.path)}

    @router.post("/api/workbench/files/open")
    async def api_workbench_file_open(request: Request):
        try:
            body = _read_json_body(await request.json())
        except ValueError:
            return localized_error_response(
                "Invalid JSON body.", "请求正文不是有效的 JSON。", 400, "invalid_json"
            )
        external_url = str(body.get("externalUrl") or "").strip()
        if external_url:
            if not _is_safe_external_url(external_url):
                return localized_error_response(
                    "Invalid URL.", "无效的网址。", 400, "invalid_url"
                )
            try:
                await asyncio.to_thread(_launch_os_open, external_url)
            except Exception:
                logger.warning("Failed to open URL %s", external_url, exc_info=True)
                return localized_error_response(
                    "Could not open URL.", "无法打开该网址。", 500, "open_failed"
                )
            return {"ok": True}

        resolved = await resolver.resolve(body)
        if resolved is None or not resolved.exists:
            return localized_error_response(
                "File no longer exists.", "文件已不存在。", 404, "file_not_found"
            )
        try:
            await asyncio.to_thread(_launch_os_open, str(resolved.path))
        except Exception:
            logger.warning("Failed to open %s", resolved.path, exc_info=True)
            return localized_error_response(
                "Could not open the file.", "无法打开此文件。", 500, "open_failed"
            )
        return {"ok": True, "path": str(resolved.path)}

    @router.post("/api/workbench/files/open-with-apps")
    async def api_workbench_file_open_with_apps(request: Request):
        try:
            body = _read_json_body(await request.json())
        except ValueError:
            return localized_error_response(
                "Invalid JSON body.", "请求正文不是有效的 JSON。", 400, "invalid_json"
            )
        external_url = str(body.get("externalUrl") or "").strip()
        if external_url:
            if not _is_safe_external_url(external_url):
                return localized_error_response(
                    "Invalid URL.", "无效的网址。", 400, "invalid_url"
                )
            return await asyncio.to_thread(_list_macos_apps_sync, "url", external_url)

        resolved = await resolver.resolve(body)
        if resolved is None or not resolved.exists:
            return localized_error_response(
                "File no longer exists.", "文件已不存在。", 404, "file_not_found"
            )
        return await asyncio.to_thread(_list_macos_apps_sync, "file", str(resolved.path))

    @router.post("/api/workbench/files/open-with")
    async def api_workbench_file_open_with(request: Request):
        try:
            body = _read_json_body(await request.json())
        except ValueError:
            return localized_error_response(
                "Invalid JSON body.", "请求正文不是有效的 JSON。", 400, "invalid_json"
            )
        app_path = str(body.get("appPath") or "").strip()
        if not app_path:
            return localized_error_response(
                "Application path is required.",
                "必须指定应用程序。",
                400,
                "app_path_required",
            )
        external_url = str(body.get("externalUrl") or "").strip()
        if external_url:
            if not _is_safe_external_url(external_url):
                return localized_error_response(
                    "Invalid URL.", "无效的网址。", 400, "invalid_url"
                )
            discovered = await asyncio.to_thread(_list_macos_apps_sync, "url", external_url)
            allowed_apps = {item["path"] for item in discovered.get("apps") or []}
            if app_path not in allowed_apps:
                return localized_error_response(
                    "Selected application is not allowed.",
                    "所选应用程序不可用。",
                    403,
                    "app_not_allowed",
                )
            await asyncio.to_thread(_launch_os_open_with, external_url, app_path)
            return {"ok": True}

        resolved = await resolver.resolve(body)
        if resolved is None or not resolved.exists:
            return localized_error_response(
                "File no longer exists.", "文件已不存在。", 404, "file_not_found"
            )
        discovered = await asyncio.to_thread(_list_macos_apps_sync, "file", str(resolved.path))
        allowed_apps = {item["path"] for item in discovered.get("apps") or []}
        if app_path not in allowed_apps:
            return localized_error_response(
                "Selected application is not allowed.",
                "所选应用程序不可用。",
                403,
                "app_not_allowed",
            )
        await asyncio.to_thread(_launch_os_open_with, str(resolved.path), app_path)
        return {"ok": True, "path": str(resolved.path)}


__all__ = ["WorkbenchFileResolver", "register_file_action_routes"]
