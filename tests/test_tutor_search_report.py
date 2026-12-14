"""The tutor sends typed, observed search status, never model text or tool arguments."""

import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
import pytest

from app.api import chat


@pytest.mark.parametrize(("report", "body_appears"), [
    ({"provider": "magpie", "status": "found", "source_count": 3, "query": "private marker"}, True),
    ({"provider": "magpie", "status": "empty", "source_count": 0}, True),
    ({"provider": "magpie", "status": "failed", "source_count": 0}, True),
    ({"provider": "magpie", "status": "cached", "source_count": 3}, True),
    ({"provider": "magpie", "status": "found", "source_count": True}, False),
    ({"provider": "magpie", "status": "found", "source_count": 0}, False),
    (None, False),
])
def test_search_events_do_not_leak_raw_tool_payload(monkeypatch, tmp_path, report, body_appears):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(chat, "_finish_reply", _noop)
    monkeypatch.setattr(chat, "_should_offer_plan", lambda *_: False)

    class Graph:
        @staticmethod
        def output():
            return {"messages": [AIMessage(content="普通合成回复，文本提到 Magpie 不代表执行。")],
                    "_web_search_report": report}

        async def ainvoke(self, *_, **__):
            return self.output()

        async def astream_events(self, *_, **__):
            yield {
                "event": "on_chain_end",
                "metadata": {"langgraph_node": "web_search_tutor" if report else "direct_tutor"},
                "data": {"output": self.output()},
            }

    monkeypatch.setattr(chat, "agent_graph", Graph())
    application = FastAPI()
    application.include_router(chat.router)
    client = TestClient(application)
    req = {"task_id": "goal", "session_id": "session", "message": "合成输入"}
    plain = client.post("/chat", json=req)
    assert plain.status_code == 200, plain.text
    streamed = client.post("/chat/stream", json=req)
    events = [json.loads(line) for line in streamed.text.splitlines()]
    assert events[-1]["event"] == "done", events
    data = events[-1]["data"]["web_search"]
    assert plain.json()["web_search"] == data
    actions = [evt["data"] for evt in events if evt["event"] == "action"]
    if body_appears:
        assert data == {**{key: report[key] for key in ("provider", "status", "source_count")}, "sources": None}
        assert actions == [{"action": "web_search", "report": data}]
    else:
        assert data is None and actions == []
    assert "private marker" not in plain.text + streamed.text


async def _noop(*_, **__):
    pass
