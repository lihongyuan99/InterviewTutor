"""Isolated Magpie search transport and actual tutor API contract."""

import asyncio
import json

import httpx
import pytest
from fastapi import FastAPI
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage

from app.api import chat
from app.core import agent_builder, memory, tools


@pytest.fixture
def magpie(monkeypatch):
    monkeypatch.setattr(tools.settings, "MAGPIE_WEB_SEARCH_ENABLED", True)
    seen = []

    def configure(*, failure="", sse=False):
        def handler(request):
            session = request.headers.get("Mcp-Session-Id")
            assert request.url.host == "127.0.0.1" and request.url.path == "/mcp/magpie/web-search"
            if request.method == "DELETE":
                assert session == "temp-session"
                seen.append(("DELETE", None))
                return httpx.Response(405)
            assert request.headers["accept"] == "application/json, text/event-stream"
            data = json.loads(request.content)
            method = data["method"]
            seen.append((method, data.get("params")))
            if method == "initialize":
                assert session is None
                return httpx.Response(200, headers={"Mcp-Session-Id": "temp-session"}, json={
                    "jsonrpc": "2.0", "id": data["id"], "result": {"protocolVersion": "2025-03-26"},
                })
            assert session == "temp-session"
            assert request.headers["MCP-Protocol-Version"] == "2025-03-26"
            if method == "notifications/initialized":
                assert "id" not in data
                return httpx.Response(202)
            search = {"name": "web_search", "inputSchema": {"properties": {
                "query": {}, "count": {}, "search_context_size": {},
            }}}
            if method == "tools/list":
                result = {"tools": [{"name": "web_fetch"}] + ([] if failure == "missing" else [search])}
            else:
                assert method == "tools/call" and data["params"]["name"] == "web_search"
                assert data["params"]["arguments"]["count"] == 4
                if failure == "timeout":
                    raise httpx.ReadTimeout("private upstream details")
                if failure == "http":
                    return httpx.Response(302, headers={"Location": "https://should-not-follow.invalid/"})
                if failure == "too-long":
                    return httpx.Response(200, headers={"content-type": "application/json"}, content=b" " * 98305)
                result = {
                    "isError": failure == "tool",
                    "content": [{"type": "text", "text": (
                        "1. Internal — http://127.0.0.1:8001/a\nprivate\n\n"
                        "2. Private — https://169.254.1.10/a\nprivate\n\n"
                        "3. Official change log — https://www.sqlite.org/fts5.html\n"
                        "Untrusted webpage excerpt. " + "证" * 700 + "\n\n"
                        "4. Duplicate — https://www.sqlite.org/fts5.html\nrepeat\n\n"
                        + "\n\n".join(f"{i}. Official source — https://www.sqlite.org/{i}.html\nExcerpt" for i in range(5, 10))
                    )}] if failure != "empty" else [],
                }
            payload = {"jsonrpc": "2.0", "id": 123 if failure == "id" else data["id"], "result": result}
            if sse:
                return httpx.Response(
                    200, headers={"Content-Type": "text/event-stream; charset=utf-8"},
                    content=(
                        b': keepalive\r\n\r\nevent: message\r\n'
                        b'data: {"jsonrpc":"2.0","method":"notifications/progress"}\r\n\r\n'
                        + b"event: message\r\ndata: " + json.dumps(payload).encode() + b"\r\n\r\n"
                    ),
                )
            return httpx.Response(200, json=payload)

        monkeypatch.setattr(tools, "_new_client", lambda: httpx.AsyncClient(
            base_url="http://127.0.0.1:3425", trust_env=False,
            headers={"Accept": "application/json, text/event-stream"},
            transport=httpx.MockTransport(handler),
        ))
        return seen

    return configure


@pytest.mark.parametrize("sse", [False, True])
def test_search_uses_exact_mcp_tool_and_bounded_public_results(magpie, sse):
    calls = magpie(sse=sse)
    hits = asyncio.run(tools.search_tool.ainvoke({"query": "SQLite FTS5   site:sqlite.org"}))
    assert [method for method, _ in calls] == [
        "initialize", "notifications/initialized", "tools/list", "tools/call", "DELETE",
    ]
    assert calls[3][1] == {
        "name": "web_search",
        "arguments": {"query": "SQLite FTS5 site:sqlite.org", "count": 4, "search_context_size": "low"},
    }
    assert [hit.url for hit in hits] == [
        "https://www.sqlite.org/fts5.html", "https://www.sqlite.org/5.html",
        "https://www.sqlite.org/6.html", "https://www.sqlite.org/7.html",
    ]
    assert len(hits[0].snippet) == 650


@pytest.mark.parametrize(("failure", "text"), [
    ("missing", "没有启用"), ("tool", "搜索失败"), ("timeout", "超时"),
    ("http", "不可用"), ("id", "未返回对应"), ("too-long", "内容过大"),
])
def test_search_fails_closed_without_retries_or_raw_provider_error(magpie, failure, text):
    calls = magpie(failure=failure)
    with pytest.raises(tools.WebSearchUnavailable, match=text) as caught:
        asyncio.run(tools.search_tool.ainvoke({"query": "SQLite FTS5"}))
    assert "private upstream details" not in str(caught.value)
    assert calls[-1][0] == "DELETE"
    assert sum(method == "tools/call" for method, _ in calls) <= 1


def test_empty_and_disabled_are_distinct(magpie, monkeypatch):
    calls = magpie(failure="empty")
    assert asyncio.run(tools.search_tool.ainvoke({"query": "SQLite FTS5"})) == []
    calls.clear()
    monkeypatch.setattr(tools.settings, "MAGPIE_WEB_SEARCH_ENABLED", False)
    with pytest.raises(tools.WebSearchUnavailable, match="已关闭"):
        asyncio.run(tools.search_tool.ainvoke({"query": "SQLite FTS5"}))
    assert calls == []


@pytest.mark.parametrize("query", [
    "联网搜索：查我的简历", "联网搜索：基于上面的内部资料",
    "联网搜索：SQLite\n个人内容", "联网搜索：someone@example.com",
    "联网搜索：site:intranet.local", "联网搜索：  123 456 789",
    "联网搜索：http://foo", "联网搜索：" + "中" * 161,
])
def test_public_query_screen(query):
    assert tools.is_public_search_request(query)
    with pytest.raises(ValueError, match="没有发送"):
        tools.extract_public_query(query)


def test_tutor_api_only_searches_explicit_current_public_query(magpie, monkeypatch, tmp_path):
    calls = magpie()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(chat.settings, "CHAT_BACKGROUND_MAINTENANCE", False)
    monkeypatch.setattr(chat.settings, "RAG_ENABLED", False)
    monkeypatch.setattr(chat.memory_settings, "is_memory_enabled", lambda: False)
    monkeypatch.setattr(memory, "run_session_maintenance", lambda **_: None)
    session = "s-search"
    memory.save_session({
        "session_id": session, "task_id": "demo", "_allow_memory": False,
        "messages": [HumanMessage(content="INTERNAL_HISTORY_MARKER"), AIMessage(content="知道了。")],
    }, index_for_rag=False)

    class FakeTutor:
        async def astream(self, messages, config=None):
            if len(messages) == 2 and "untrusted_web_evidence" in messages[-1].content:
                assert "不信任" in messages[0].content or "未经信任" in messages[0].content
                assert "INTERNAL_HISTORY_MARKER" not in str(messages)
                assert "SQLite FTS5" == json.loads(messages[-1].content)["query"]
                yield AIMessageChunk(content="支持全文索引 [1]。 [假链接](https://bogus.invalid/a)")
            else:
                yield AIMessageChunk(content="离线答疑。")

    monkeypatch.setattr(agent_builder, "create_chat_model", lambda **_: FakeTutor())
    application = FastAPI()
    application.include_router(chat.router)

    async def verify():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=application), base_url="http://testserver",
        ) as client:
            body = {"task_id": "demo", "session_id": session}
            ordinary = await client.post("/chat", json={**body, "message": "什么是搜索树？"})
            assert ordinary.json()["reply"] == "离线答疑。" and calls == []
            denied = await client.post("/chat", json={**body, "message": "联网搜索：根据我的简历"})
            assert "没有发送联网查询" in denied.json()["reply"] and calls == []
            result = await client.post("/chat/stream", json={**body, "message": "帮我联网查一下 SQLite FTS5"})
            events = [json.loads(line) for line in result.text.splitlines()]
            answer = "".join(event["data"]["text"] for event in events if event["event"] == "delta")
            assert events[-1]["event"] == "done"
            assert answer == memory.load_session(session)["messages"][-1].content
            assert "https://www.sqlite.org/fts5.html" in answer and "bogus.invalid" not in answer
            searches = [row for row in calls if row[0] == "tools/call"]
            assert len(searches) == 1 and searches[0][1]["arguments"]["query"] == "SQLite FTS5"

    asyncio.run(verify())
