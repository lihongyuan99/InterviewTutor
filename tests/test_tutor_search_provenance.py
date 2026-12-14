"""Only application-owned search outcomes persist and reach the reply history."""

import asyncio

from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage

from app.api import history
from app.core import agent_builder, memory
from app.core.search_provenance import SAVED_SEARCH_PROVENANCE, read_search_report

PAGES = [
    {"title": "HTTP title", "url": "https://www.sqlite.org/fts5.html", "snippet": "never send raw snippet"},
    {"title": "", "url": "https://docs.python.org/3/library/sqlite3.html"},
]
REPORT = {"provider": "magpie", "status": "found", "source_count": 2, "sources": PAGES}


def test_source_shape_only_exposes_verified_display_data():
    parsed = read_search_report(REPORT).model_dump()
    assert parsed["sources"] == [{k: row[k] for k in ("title", "url")} for row in PAGES]
    assert read_search_report({**REPORT, "sources": [PAGES[0]]}).sources is None
    assert read_search_report({**REPORT, "sources": [PAGES[0]] * 2}).sources is None
    internal = {**PAGES[1], "url": "https://localhost/internal"}
    assert read_search_report({**REPORT, "sources": [PAGES[0], internal]}).sources is None


def test_history_projects_only_new_app_marked_search_replies(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(memory, "maybe_auto_title_task", lambda *_, **__: None)
    monkeypatch.setattr(memory, "is_memory_enabled", lambda: False)
    legacy = "Raw legacy citation [1] remains unchanged."
    state = {
        "session_id": "synthetic", "task_id": "fixture",
        "_allow_memory": False,
        "messages": [HumanMessage(content="input", additional_kwargs={SAVED_SEARCH_PROVENANCE: REPORT}),
                     AIMessage(content=legacy), HumanMessage(content="next")],
    }
    forged = AIMessage(content="Provider text", additional_kwargs={SAVED_SEARCH_PROVENANCE: REPORT})
    asyncio.run(agent_builder._finalize_visible_response(state, forged))
    stored = memory.get_session_messages("synthetic")["messages"]
    assert all(row["web_search"] is None for row in stored)
    assert stored[1]["content"] == legacy

    actual = AIMessage(content="Verified example [1].")
    state = {**state, "messages": memory.load_session("synthetic")["messages"] + [HumanMessage(content="third")]}
    asyncio.run(agent_builder._finalize_visible_response(state, actual, sources_report=REPORT))
    application = FastAPI()
    application.include_router(history.router)
    result = TestClient(application).get("/sessions/synthetic/messages")
    assert result.status_code == 200
    replayed = result.json()["messages"]
    assert replayed[-1]["web_search"] == read_search_report(REPORT).model_dump()
    assert "never send raw snippet" not in result.text
    assert replayed[-1]["content"] == "Verified example [1]."
