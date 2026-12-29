from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from cyrene.workbench.http.workbench import file_actions
from cyrene.workbench.projects.project_files import ProjectFileService


def _make_app(tmp_path: Path, monkeypatch):
    workspace = tmp_path / "project_ws"
    workspace.mkdir()
    sample = workspace / "floating-dragon-garden.html"
    sample.write_text("<h1>Dragon</h1>", encoding="utf-8")
    subdir = workspace / "src"
    subdir.mkdir()
    nested = subdir / "app.py"
    nested.write_text("print('hi')\n", encoding="utf-8")

    uploads_dir = tmp_path / "uploads"
    uploads_dir.mkdir()
    upload_file = uploads_dir / "abc_notes.txt"
    upload_file.write_text("hello upload", encoding="utf-8")

    exports_dir = tmp_path / "exports"
    exports_dir.mkdir()
    export_file = exports_dir / "exp_report.pdf"
    export_file.write_bytes(b"%PDF-1.4\n")

    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")

    monkeypatch.setattr(file_actions, "WORKSPACE_DIR", workspace)
    monkeypatch.setattr(file_actions, "UPLOADS_DIR", uploads_dir)
    monkeypatch.setattr(file_actions, "EXPORTS_DIR", exports_dir)
    monkeypatch.setattr(file_actions, "DATA_DIR", tmp_path / "data")

    project = {"id": "proj-1", "workspacePath": str(workspace)}
    chat = {
        "id": "chat-1",
        "projectId": "proj-1",
        "generatedFiles": [{"path": "floating-dragon-garden.html", "name": "floating-dragon-garden.html"}],
    }

    async def resolve_ws_async(proj):
        return str(proj["workspacePath"])

    project_files = ProjectFileService(
        find_project=lambda pid: project if pid == "proj-1" else None,
        resolve_workspace=lambda proj: str(proj["workspacePath"]),
        resolve_workspace_async=resolve_ws_async,
    )

    chat_repo = SimpleNamespace(
        read=lambda: {"chats": [chat]},
        find=lambda payload, cid: chat if cid == "chat-1" else None,
    )
    chat_service = SimpleNamespace(
        repository=chat_repo,
        resolve_chat_workspace_dir=lambda c, p, resolver: resolver(p),
    )
    runtime_obj = SimpleNamespace(
        read_store=lambda: {"projects": [project]},
        find_project=lambda store, pid: project if pid == "proj-1" else None,
        resolve_workspace_dir=lambda proj: str(proj["workspacePath"]),
    )
    chat_context = SimpleNamespace(
        service=chat_service,
        runtime=lambda: runtime_obj,
        knowledge=None,
    )

    app = FastAPI()
    file_actions.register_file_action_routes(app.router, chat_context, project_files)
    # Point the resolver's ChatAttachmentService at our temp dirs.
    return (
        app,
        TestClient(app),
        {
            "workspace": workspace,
            "sample": sample,
            "subdir": subdir,
            "nested": nested,
            "uploads_dir": uploads_dir,
            "upload_file": upload_file,
            "exports_dir": exports_dir,
            "export_file": export_file,
            "outside": outside,
        },
    )


def test_resolve_project_chat_directory_and_reject_traversal(tmp_path: Path, monkeypatch):
    _app, client, paths = _make_app(tmp_path, monkeypatch)

    resp = client.post(
        "/api/workbench/files/resolve",
        json={
            "url": "/api/projects/proj-1/files/content/floating-dragon-garden.html",
            "name": "floating-dragon-garden.html",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["exists"] is True
    assert body["isDirectory"] is False
    assert body["path"] == str(paths["sample"].resolve())
    assert "download=1" in body["downloadUrl"]

    chat_resp = client.post(
        "/api/workbench/files/resolve",
        json={
            "chatId": "chat-1",
            "path": "src/app.py",
            "name": "app.py",
        },
    )
    assert chat_resp.status_code == 200
    chat_body = chat_resp.json()
    assert chat_body["ok"] is True
    assert chat_body["path"] == str(paths["nested"].resolve())
    assert chat_body["downloadUrl"].startswith("/api/workbench/files/download?")

    dir_resp = client.post(
        "/api/workbench/files/resolve",
        json={"projectId": "proj-1", "path": "src"},
    )
    assert dir_resp.status_code == 200
    dir_body = dir_resp.json()
    assert dir_body["ok"] is True
    assert dir_body["isDirectory"] is True
    assert dir_body["downloadUrl"] == ""

    traversal = client.post(
        "/api/workbench/files/resolve",
        json={"projectId": "proj-1", "path": "../outside.txt"},
    )
    assert traversal.status_code == 200
    assert traversal.json()["ok"] is False

    outside_abs = client.post(
        "/api/workbench/files/resolve",
        json={"path": str(paths["outside"])},
    )
    assert outside_abs.status_code == 200
    assert outside_abs.json()["ok"] is False

    upload_resp = client.post(
        "/api/workbench/files/resolve",
        json={"url": "/api/workbench/uploads/abc_notes.txt", "name": "notes.txt"},
    )
    assert upload_resp.status_code == 200
    upload_body = upload_resp.json()
    assert upload_body["ok"] is True
    assert upload_body["path"] == str(paths["upload_file"].resolve())
    assert "download=1" in upload_body["downloadUrl"]

    export_resp = client.post(
        "/api/workbench/files/resolve",
        json={"url": "/api/workbench/exports/exp_report.pdf", "name": "report.pdf"},
    )
    assert export_resp.status_code == 200
    export_body = export_resp.json()
    assert export_body["ok"] is True
    assert export_body["path"] == str(paths["export_file"].resolve())
    assert "download=1" in export_body["downloadUrl"]


def test_forced_download_returns_attachment_and_rejects_directories(tmp_path: Path, monkeypatch):
    _app, client, paths = _make_app(tmp_path, monkeypatch)

    dl = client.get(
        "/api/workbench/files/download",
        params={"chatId": "chat-1", "path": "floating-dragon-garden.html", "name": "floating-dragon-garden.html"},
    )
    assert dl.status_code == 200
    assert "attachment" in dl.headers.get("content-disposition", "")
    assert dl.text == "<h1>Dragon</h1>"

    dir_dl = client.get(
        "/api/workbench/files/download",
        params={"projectId": "proj-1", "path": "src"},
    )
    assert dir_dl.status_code == 400


def test_open_reveal_and_url_validation(tmp_path: Path, monkeypatch):
    _app, client, paths = _make_app(tmp_path, monkeypatch)
    launched: list[tuple[str, str]] = []
    monkeypatch.setattr(file_actions, "_launch_os_open", lambda target: launched.append(("open", target)))
    monkeypatch.setattr(file_actions, "_launch_os_reveal", lambda target: launched.append(("reveal", str(target))))

    reveal_resp = client.post(
        "/api/workbench/files/reveal",
        json={"projectId": "proj-1", "path": "floating-dragon-garden.html"},
    )
    assert reveal_resp.status_code == 200
    assert launched[-1] == ("reveal", str(paths["sample"].resolve()))

    open_resp = client.post(
        "/api/workbench/files/open",
        json={"projectId": "proj-1", "path": "floating-dragon-garden.html"},
    )
    assert open_resp.status_code == 200
    assert launched[-1] == ("open", str(paths["sample"].resolve()))

    url_ok = client.post(
        "/api/workbench/files/open",
        json={"externalUrl": "https://example.com/docs"},
    )
    assert url_ok.status_code == 200
    assert launched[-1] == ("open", "https://example.com/docs")

    url_bad = client.post(
        "/api/workbench/files/open",
        json={"externalUrl": "javascript:alert(1)"},
    )
    assert url_bad.status_code == 400
