"""Count the final bounded prompt, without real models or external services."""

import asyncio
import json

from fastapi import FastAPI
import httpx
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage
import pytest

from app.api import chat, history
from app.core import agent_builder as agent, context_budget, llm_settings, memory, tools
from app.core.context_usage import SAVED_CONTEXT_USAGE, usage_from_reply
from app.core.tutor_options import TutorInvocation, tutor_invocation


def settings(monkeypatch):
    provider = llm_settings.ProviderConfig(
        id="fixture-local", name="Fixture", api_base_url="http://127.0.0.1:8000/v1",
        api_key="synthetic", max_tokens=4096,
        active_model="fixture-tutor", models=[{"id": "fixture-tutor", "name": "Fixture tutor"}],
    )
    options = llm_settings.LLMSettings(active_provider_id=provider.id, providers=[provider])
    monkeypatch.setattr(context_budget, "load_llm_settings", lambda: options)
    monkeypatch.setattr(chat.settings, "CHAT_CONTEXT_WINDOW_TOKENS", 8192)
    monkeypatch.setattr(chat.settings, "RAG_ENABLED", False)
    return provider


def test_report_uses_only_admitted_messages_at_selected_budget(monkeypatch, tmp_path):
    provider = settings(monkeypatch)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(agent.context, "is_memory_enabled", lambda: False)
    monkeypatch.setattr(memory, "maybe_auto_title_task", lambda *_: None)
    sent = []

    class Tutor:
        model_name = "fixture-tutor"

        async def astream(self, inputs, **_):
            sent.append(inputs)
            yield AIMessageChunk(content="可见的合成答复")

    monkeypatch.setattr(agent, "create_chat_model", lambda **_: Tutor())
    state = {"task_id": "goal", "session_id": "measured", "_allow_memory": False,
             "messages": [HumanMessage(content="历史提问" * 800), AIMessage(content="前一条历史答复" * 150),
                          HumanMessage(content="当前问题" * 30_000)],
             "conversation_summary": "已保留的摘要" * 50}
    token = tutor_invocation.set(TutorInvocation(provider, "max", 16384))
    try:
        reply = asyncio.run(agent.direct_tutor_node(state))
    finally:
        tutor_invocation.reset(token)
    report = usage_from_reply(reply["messages"][-1])
    messages, = sent
    assert report.project_window == 16384 and report.output_reserved == 4096
    assert report.template_reserve == 1638 and report.effort == "max"
    assert report.input_used == sum(map(context_budget.message_cost, messages))
    assert report.current_turn == context_budget.message_cost(messages[-1])
    assert report.input_used <= report.input_limit == 10650
    assert report.background == 0 and report.history == 0  # omitted for this oversized current turn
    assert "当前问题" not in json.dumps(report.model_dump(), ensure_ascii=False)
    assert usage_from_reply(memory.load_session("measured")["messages"][-1]) == report


def test_real_chat_endpoints_and_old_history_do_not_reuse_previous_estimate(monkeypatch, tmp_path):
    settings(monkeypatch)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(chat.settings, "MAGPIE_WEB_SEARCH_ENABLED", True)
    monkeypatch.setattr(chat.settings, "CHAT_BACKGROUND_MAINTENANCE", False)
    monkeypatch.setattr(chat.memory_settings, "is_memory_enabled", lambda: False)
    monkeypatch.setattr(memory, "run_session_maintenance", lambda *_, **__: None)
    monkeypatch.setattr(memory, "maybe_auto_title_task", lambda *_: None)
    monkeypatch.setattr(chat, "_should_offer_plan", lambda *_: False)
    monkeypatch.setattr(agent.context, "training_context", lambda _: "")
    monkeypatch.setattr(agent.context, "prepare_recall", lambda _: "")
    sent = []
    searched = []

    class Tutor:
        async def astream(self, inputs, **_):
            sent.append(inputs)
            # Provider metadata cannot create an application-owned estimate.
            yield AIMessageChunk(content="模拟正文", additional_kwargs={SAVED_CONTEXT_USAGE: {"fake": 1}})

        def with_structured_output(self, schema):
            return self

        async def ainvoke(self, inputs):
            return agent._default_execution_plan()

    class Search:
        async def ainvoke(self, payload):
            searched.append(payload)
            return [tools.SearchHit("SQLite", "https://sqlite.org/fts5.html", "fixture")]

    monkeypatch.setattr(agent, "create_chat_model", lambda **_: Tutor())
    monkeypatch.setattr(agent, "search_tool", Search())
    app = FastAPI()
    app.include_router(chat.router)
    app.include_router(history.router, prefix="/history")

    async def verify():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            base = {"task_id": "goal", "session_id": "fixture-session"}
            plain = await client.post("/chat", json={**base, "message": "B+ 树怎样维持平衡？"})
            assert plain.status_code == 200, plain.text
            report = plain.json()["context_usage"]
            assert report["role"] == "tutor" and report["project_window"] == 8192
            assert report["input_used"] == sum(map(context_budget.message_cost, sent[-1]))
            assert report["input_limit"] == 8192 - 819 - 2000
            sh = await client.post("/chat/stream", json={**base, "message": "B+ 树的叶子节点存什么？"})
            events = [json.loads(line) for line in sh.text.splitlines()]
            stream_report = events[-1]["data"]["context_usage"]
            assert stream_report["history"] > 0 and stream_report["input_used"] > 0
            ret = await client.post("/chat/stream", json={**base, "message": "联网搜索：SQLite FTS5 文档"})
            events = [json.loads(line) for line in ret.text.splitlines()]
            assert events[-1]["data"]["context_usage"] is None
            assert events[-1]["data"]["web_search"]["status"] == "found"
            assert searched == [{"query": "SQLite FTS5 文档"}]
            saved = (await client.get("/history/sessions/fixture-session/messages")).json()["messages"]
            assert saved[-3]["context_usage"] == stream_report
            assert saved[-1]["context_usage"] is None
            assert all(msg["context_usage"] is None for msg in saved if msg["role"] == "user")

    asyncio.run(verify())
