"""Bounded automatic Magpie decisions, using only synthetic messages and no network."""

import asyncio

from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, SystemMessage
import pytest

from app.core import agent_builder as agent
from app.core import memory, tools
from app.core.config import settings


class Structured:
    def __init__(self, schema, planner, record):
        self.schema, self.planner, self.record = schema, planner, record

    async def ainvoke(self, prompts):
        if self.schema is agent.WebSearchDecision:
            self.record.append(prompts)
            return await self.planner()
        assert self.schema is agent.ExecutionPlan
        return agent._default_execution_plan()


class SyntheticTutor:
    def __init__(self, planner, record, synthesis):
        self.planner, self.record, self.synthesis = planner, record, synthesis

    def with_structured_output(self, schema):
        return Structured(schema, self.planner, self.record)

    async def ainvoke(self, _):
        return AIMessage(content="常规回答，未核实最新网页。")

    async def astream(self, inputs, config=None):
        if len(inputs) == 2 and "untrusted_web_evidence" in str(inputs[-1].content):
            self.synthesis.append(inputs)
            yield AIMessageChunk(content=[
                {"type": "thinking", "text": "synthetic-hidden-process"},
                {"type": "text", "text": "网页证据摘要 [1]"},
            ])
        else:
            yield AIMessageChunk(content="常规回答，未核实最新网页。")


@pytest.fixture
def flow(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(memory, "get_task_plan_data", lambda _: {})
    monkeypatch.setattr(memory, "has_task_plan", lambda _: False)
    monkeypatch.setattr(settings, "CHAT_FAST_ROUTE_ENABLED", True)
    monkeypatch.setattr(settings, "RAG_ENABLED", False)
    monkeypatch.setattr(settings, "MAGPIE_WEB_SEARCH_ENABLED", True)
    # Existing tutoring responses may use their usual context. The dedicated
    # search gate and evidence writer never receive any of that context.
    monkeypatch.setattr(agent.context, "prepare_recall", lambda _: "RECALLED PRIVATE SOURCE")
    monkeypatch.setattr(agent.context, "training_context", lambda _: "PRIVATE TRAINING METADATA")
    planned, called, written = [], [], []
    graph = agent.build_agent()
    hit = tools.SearchHit("SQLite FTS5", "https://sqlite.org/fts5.html", "Official documentation excerpt.")

    def run(text, choice=None, *, extras=None, failure=None, disabled=False):
        async def planner():
            if failure == "planner-timeout":
                await asyncio.sleep(.03)
                raise AssertionError("deadline not enforced")
            return choice

        def factory(**params):
            if params.get("role") == "router" and params.get("max_tokens") == 210:
                assert params["max_retries"] == 0
            return SyntheticTutor(planner, planned, written)

        class Search:
            async def ainvoke(self, query):
                called.append(query)
                if failure == "transport":
                    raise tools.WebSearchUnavailable("网关故障，没有返回联网结果。")
                return [] if failure == "empty" else [hit]

        monkeypatch.setattr(agent, "create_chat_model", factory)
        monkeypatch.setattr(agent, "search_tool", Search())
        monkeypatch.setattr(settings, "MAGPIE_WEB_SEARCH_ENABLED", not disabled)
        if failure == "planner-timeout":
            monkeypatch.setattr(agent, "WEB_SEARCH_DECISION_TIMEOUT", .008)
        state = {
            "task_id": "test-goal", "session_id": "test-session", "current_topic": "SENSITIVE SUBJECT",
            "messages": [HumanMessage(content="SYNTHETIC PRIVATE HISTORY"),
                         AIMessage(content="SYNTHETIC PRIVATE REPLY"),
                         HumanMessage(content=text, additional_kwargs=extras or {})],
            "conversation_summary": "SYNTHETIC PRIVATE SUMMARY", "_allow_memory": False,
            "_web_search_report": {"provider": "magpie", "status": "found", "source_count": 2},
        }
        return asyncio.run(graph.ainvoke(state))

    return run, planned, called, written


def test_actual_model_choice_can_search_an_exact_public_span_once(flow):
    run, planned, calls, synth = flow
    text = "SQLite FTS5 的最新官方文档怎么解释 BM25？"
    decision = agent.WebSearchDecision(search=True, query="SQLite FTS5 的最新官方文档")
    state = run(text, decision)
    assert state["_route_source"] == "auto_web_search"
    assert state["_web_search_report"] == {
        "provider": "magpie", "status": "found", "source_count": 1,
        "sources": [{"title": "SQLite FTS5", "url": "https://sqlite.org/fts5.html"}],
    }
    assert state["_web_search_query"] is None
    assert calls == [{"query": "SQLite FTS5 的最新官方文档"}]
    prompts, = planned
    assert len(prompts) == 2 and isinstance(prompts[0], SystemMessage)
    assert prompts[1].content == tools.public_search_turn(text)
    assert "PRIVATE" not in str(planned + synth)
    assert "https://sqlite.org/fts5.html" in state["messages"][-1].content
    assert "synthetic-hidden-process" not in state["messages"][-1].content
    loaded = memory.load_session("test-session")
    assert "_web_search_report" not in loaded and "_web_search_query" not in loaded


@pytest.mark.parametrize("proposed", ["", "SQLite password", "FTS5 current SQLite", "https://sqlite.org/fts5.html"])
def test_generated_or_reordered_queries_do_not_leave_tutor(flow, proposed):
    run, planned, calls, synth = flow
    state = run("SQLite FTS5 最新发布记录是什么？", agent.WebSearchDecision(search=True, query=proposed))
    assert len(planned) == 1
    assert not calls and not synth and state["_web_search_report"] is None
    assert "未核实" in state["messages"][-1].content


def test_model_can_decline_when_gate_suspects_a_public_fact(flow):
    run, planned, calls, _ = flow
    state = run("版本号有什么用？", agent.WebSearchDecision(search=False, query="版本号"))
    assert len(planned) == 1 and not calls and state["_web_search_report"] is None


def test_timeout_leaves_plain_tutoring_and_no_search_report(flow):
    run, planned, calls, _ = flow
    state = run("最新的 SQLite 版本什么时候发布？", failure="planner-timeout")
    assert len(planned) == 1 and not calls and state["_web_search_report"] is None
    assert "未核实" in state["messages"][-1].content


@pytest.mark.parametrize(("message", "extras"), [
    ("能否查一下我们公司的内部选型和新版 Redis？", None),
    ("帮我查一下 SQLite 版本和我在附件里的配置", None),
    ("Can you look up our company's private upgrade notes for SQLite?", None),
    ("查一下 SQLite 最新版本", {"attachments": [{"filename": "private-note.txt"}]}),
    ("查一下 192.168.1.1 的暴露服务", None),
    ("查一下如何入侵这个站点", None),
    ("查一下候选人个人信息的最新变化", None),
    ("能查一下本机安装的 SQLite 版本吗？", None),
])
def test_private_attachments_and_target_inputs_do_not_reach_planner_or_search(flow, message, extras):
    run, planned, calls, _ = flow
    state = run(message, agent.WebSearchDecision(search=True, query="SQLite"), extras=extras)
    assert not planned and not calls and state["_web_search_report"] is None
    assert "没有联网" in state["messages"][-1].content


@pytest.mark.parametrize("message", [
    "只查题库：SQLite 最新版本",
    "深查题库：官方文档中的 SQLite",
    "不要联网。讲一下 SQLite 最新特性。",
    "别搜索。SQLite FTS5 版本发生了什么变化？",
    "什么是 B+ 树？",
])
def test_offline_and_ordinary_prompts_do_not_invoke_search_planner(flow, message):
    run, planned, calls, _ = flow
    state = run(message, agent.WebSearchDecision(search=True, query="SQLite"))
    assert not planned and not calls and state["_web_search_report"] is None


@pytest.mark.parametrize(("failure", "status"), [("empty", "empty"), ("transport", "failed"), (None, "found")])
def test_explicit_search_preserves_direct_and_authentic_result_status(flow, failure, status):
    run, planned, calls, _ = flow
    state = run("联网搜索：SQLite FTS5 公开文档", failure=failure)
    assert not planned and calls == [{"query": "SQLite FTS5 公开文档"}]
    expected = {"provider": "magpie", "status": status, "source_count": int(status == "found")}
    if status == "found":
        expected["sources"] = [{"title": "SQLite FTS5", "url": "https://sqlite.org/fts5.html"}]
    assert state["_web_search_report"] == expected


def test_disabled_explicit_request_does_not_claim_search(flow):
    run, planned, calls, _ = flow
    state = run("联网搜索：SQLite 文档", disabled=True)
    assert "已关闭" in state["messages"][-1].content
    assert not planned and not calls and state["_web_search_report"] is None


def test_output_is_extracted_from_original_public_turn_not_model_capitalization():
    assert tools.grounded_search_query("SQLite FTS5 版本记录", "sqlite fts5") == "SQLite FTS5"
    assert tools.grounded_search_query("SQLite FTS5 版本记录", "新增 SQLite FTS5") is None
    assert tools.grounded_search_query("查看 127.0.0.1 私网设置", "查看") is None
