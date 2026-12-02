"""Exercise the actual chat HTTP routes on the populated synthetic SQLite store."""
import argparse
import json
import statistics
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from cyrene.core.plugin import PluginRegistry
from cyrene.plugins.builtin.cyrene_composer_context.application import ComposerContextService
from cyrene.workbench.chat import chat_application
from cyrene.workbench.chat.chat_repository import ChatRepository
from cyrene.workbench.chat.conversation_context_service import AgentContextRepository, ConversationContextQueryService
from cyrene.workbench.http.workbench.chat_routes.detail_routes import _register_get_route


def measure(directory):
    if not (directory / "seed.log").exists():
        raise ValueError("A dedicated synthetic fixture is required")
    repo = ChatRepository(str(directory / "workbench.db"))
    repo.mutate_metadata("bench", lambda chat: chat.update(generatedFiles=[], soulActive=False, workspaceActive=False))
    service = SimpleNamespace(repository=repo, public_chat_light=chat_application.public_chat_light,
        public_chat_full=chat_application.public_chat_full, prune_orphaned_fork_metadata=chat_application.prune_orphaned_fork_metadata,
        prewarm_workspace_changes=lambda *_: None, resolve_chat_workspace_dir=lambda *_: directory,
        sync_chat_generated_files=lambda *_: None)
    query = ConversationContextQueryService(chats=repo, agent_states=AgentContextRepository(directory / "context"),
        default_model=lambda:"", context_limit=lambda _:128000, approx_token_count=len)
    context = SimpleNamespace(service=service, conversation_context=query,
        runtime=lambda: SimpleNamespace(read_store=lambda:{}, find_project=lambda *_:None))
    router = APIRouter()
    _register_get_route(router, context)
    app = FastAPI()
    app.include_router(router)
    samples = {}
    composer = ComposerContextService(PluginRegistry(), service_resolver=lambda _:None)
    with patch.object(chat_application, "_composer_context_service", return_value=composer), TestClient(app) as client:
        def get(name, path="", **params):
            start = time.perf_counter()
            response = client.get("/api/workbench/chats/bench"+path, params=params)
            response.raise_for_status()
            payload = response.json()
            samples.setdefault(name, []).append((time.perf_counter()-start)*1000)
            return payload
        for _ in range(20):
            first = get("detail", window=64, sync_revision="")
            chat = first["chat"]
            assert len(chat["messages"]) == 64 and chat["messageCount"] >= 64
            assert len(get("older", window=64, before=chat["historyBefore"])["chat"]["messages"]) == 64
            assert get("unchanged", window=64, sync_revision=first["revision"])["unchanged"]
            assert get("status", "/status")["chat"]["id"] == "bench"
    results = {name:{"n":len(times),"median":round(statistics.median(times),3),"p95":round(sorted(times)[18],3)}
               for name,times in samples.items()}
    assert all(result["p95"] < 500 for result in results.values())
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    print(json.dumps(measure(parser.parse_args().directory), indent=2))
