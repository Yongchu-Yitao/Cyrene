"""Tests for tool image snapshot serving and structured trace enrichment."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from cyrene.workbench.chat.chat_attachment_service import (
    ChatAttachmentError,
    ChatAttachmentService,
)
from cyrene.workbench.chat.run_timeline import RunTimeline
from cyrene.workbench.core_adapter.tool_activity_projection import (
    project_tool_activity_messages,
    public_image_observation,
    tool_completed_payload,
)
from cyrene.workbench.http.workbench.chat_routes.attachment_routes import (
    register_attachment_routes,
)


def test_resolve_tool_snapshot_validates_extension_and_traversal(tmp_path):
    snapshots_dir = tmp_path / "snapshots"
    snapshots_dir.mkdir()
    sample = snapshots_dir / "de35ec45e44988195b6fc484.png"
    sample.write_bytes(b"\x89PNG\r\n\x1a\n")
    (snapshots_dir / "secret.txt").write_text("nope", encoding="utf-8")

    service = ChatAttachmentService(
        uploads_dir=tmp_path / "uploads",
        exports_dir=tmp_path / "exports",
        snapshots_dir=snapshots_dir,
    )

    assert service.resolve_tool_snapshot("de35ec45e44988195b6fc484.png") == sample.resolve()

    for bad in ("../secret.png", "sub/a.png", "secret.txt", ""):
        try:
            service.resolve_tool_snapshot(bad)
            raise AssertionError(f"Expected rejection for {bad!r}")
        except ChatAttachmentError as exc:
            assert exc.status_code == 400

    try:
        service.resolve_tool_snapshot("missing1234567890abcdef12.png")
        raise AssertionError("Expected 404 for missing snapshot")
    except ChatAttachmentError as exc:
        assert exc.status_code == 404


def test_tool_snapshot_route_serves_image_and_rejects_invalid(tmp_path, monkeypatch):
    snapshots_dir = tmp_path / "snapshots"
    snapshots_dir.mkdir()
    png_bytes = b"\x89PNG\r\n\x1a\nfake"
    (snapshots_dir / "c43ca994c37d9d3df5103fa8.png").write_bytes(png_bytes)

    monkeypatch.setattr(
        "cyrene.workbench.http.workbench.chat_routes.attachment_routes.ChatAttachmentService",
        lambda: ChatAttachmentService(
            uploads_dir=tmp_path / "uploads",
            exports_dir=tmp_path / "exports",
            snapshots_dir=snapshots_dir,
        ),
    )
    app = FastAPI()
    register_attachment_routes(app)
    client = TestClient(app)

    ok = client.get("/api/workbench/tool-snapshots/c43ca994c37d9d3df5103fa8.png")
    assert ok.status_code == 200
    assert ok.content == png_bytes

    bad = client.get("/api/workbench/tool-snapshots/not-an-image.txt")
    assert bad.status_code == 400

    missing = client.get("/api/workbench/tool-snapshots/000000000000000000000000.png")
    assert missing.status_code == 404


def test_image_observation_enriches_trace_and_strips_internal_metadata():
    raw_result = {
        "kind": "image",
        "path": "/workspace/.cyrene/scratch/imu/sec_y42.5.png",
        "image_meta": {"format": "PNG", "width": 1000, "height": 1000},
        "note": "图片已直接加载到当前视觉上下文中。",
        "_cyrene_image_observation": {
            "path": "/Users/syw/Library/Application Support/Cyrene/data/attachment_cache/snapshots/de35ec45e44988195b6fc484.png",
            "source_path": "/workspace/.cyrene/scratch/imu/sec_y42.5.png",
            "mime_type": "image/png",
            "format": "PNG",
            "width": 1000,
            "height": 1000,
            "original_width": 1000,
            "original_height": 1000,
        },
    }

    obs = public_image_observation(raw_result)
    assert obs == {
        "snapshotId": "de35ec45e44988195b6fc484.png",
        "url": "/api/workbench/tool-snapshots/de35ec45e44988195b6fc484.png",
        "name": "sec_y42.5.png",
        "path": "/workspace/.cyrene/scratch/imu/sec_y42.5.png",
        "mimeType": "image/png",
        "format": "PNG",
        "width": 1000,
        "height": 1000,
    }

    # Live payload strips _cyrene_image_observation from outputSummary
    live = tool_completed_payload(
        {"call_id": "call_1", "name": "Read", "success": True, "value": raw_result},
        raw_result,
        "completed",
    )
    assert live["imageObservation"] == obs
    assert "_cyrene_image_observation" not in str(live["outputSummary"])

    # RunTimeline preserves imageObservation and clean preview
    tl = RunTimeline("run_img")
    tl.apply({
        "type": "tool.started",
        "eventId": "e1",
        "timestamp": "2026-12-29T10:00:00+00:00",
        "payload": {"toolCallId": "call_1", "name": "Read", "args": {"path": raw_result["path"]}},
    })
    tl.apply({
        "type": "tool.completed",
        "eventId": "e2",
        "timestamp": "2026-12-29T10:00:01+00:00",
        "payload": live,
    })
    entry = tl.messages()[0]["trace"][0]
    assert entry["imageObservation"] == obs
    assert "_cyrene_image_observation" not in entry.get("preview", "")

    # Durable projection also preserves imageObservation & input and strips internal key
    snapshot = {
        "nodes": [
            {
                "id": "a1",
                "created_at": "2026-12-29T10:00:00+00:00",
                "value": {
                    "role": "assistant",
                    "run_id": "run_img",
                    "session_end_complete": True,
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "name": "Read",
                            "arguments": {"path": raw_result["path"]},
                        }
                    ],
                },
            },
            {
                "id": "r1",
                "parent_id": "a1",
                "created_at": "2026-12-29T10:00:01+00:00",
                "value": {
                    "role": "tool_results",
                    "run_id": "run_img",
                    "results": [
                        {
                            "call_id": "call_1",
                            "name": "Read",
                            "success": True,
                            "value": raw_result,
                        }
                    ],
                },
            },
        ]
    }
    projected = project_tool_activity_messages(snapshot, "run_img")[0]["trace"][0]
    assert projected["imageObservation"] == obs
    assert projected["input"] == {"path": raw_result["path"]}
    assert "_cyrene_image_observation" not in projected.get("preview", "")
