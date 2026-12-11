import json
import pytest

from cyrene.core.plugin import PluginContext


@pytest.mark.asyncio
async def test_send_file_deduplicates_unchanged_file_within_same_round(tmp_path, monkeypatch):
    from cyrene.plugins.builtin.cyrene_delivery import send_file

    artifact = tmp_path / "report.md"
    artifact.write_text("v1", encoding="utf-8")
    events = []
    register_calls = []

    monkeypatch.setattr(send_file, "resolve_exportable_path", lambda p: artifact)

    def fake_register(path, **kw):
        register_calls.append(path)
        return {
            "id": f"report-{len(register_calls)}.md",
            "path": path,
            "name": kw.get("display_name") or "report.md",
            "size": artifact.stat().st_size,
            "content_type": "text/markdown",
            "kind": "code",
            "url": f"/api/workbench/exports/report-{len(register_calls)}.md",
        }

    monkeypatch.setattr(send_file, "register_generated_attachment", fake_register)

    ctx_r1 = PluginContext(
        workspace=tmp_path,
        services={"runtime_events": events.append},
        data={"session_id": "sess_dedupe", "round_id": "round_1"},
    )

    first = json.loads(await send_file.handler({"path": str(artifact), "text": "first"}, ctx_r1))
    assert first["status"] == "sent"
    assert len(register_calls) == 1
    assert len(events) == 2

    # Same round, same unchanged file -> deduplicated, no extra publish/register.
    second = json.loads(await send_file.handler({"path": str(artifact), "text": "second"}, ctx_r1))
    assert second["status"] == "already_sent"
    assert second["attachment"]["id"] == first["attachment"]["id"]
    assert len(register_calls) == 1
    assert len(events) == 2

    # Same round, file updated -> allowed to send updated version.
    artifact.write_text("v2-updated-content", encoding="utf-8")
    third = json.loads(await send_file.handler({"path": str(artifact), "text": "updated"}, ctx_r1))
    assert third["status"] == "sent"
    assert len(register_calls) == 2
    assert len(events) == 4

    # New round, unchanged file -> allowed to send again.
    ctx_r2 = PluginContext(
        workspace=tmp_path,
        services={"runtime_events": events.append},
        data={"session_id": "sess_dedupe", "round_id": "round_2"},
    )
    fourth = json.loads(await send_file.handler({"path": str(artifact), "text": "next round"}, ctx_r2))
    assert fourth["status"] == "sent"
    assert len(register_calls) == 3
    assert len(events) == 6
