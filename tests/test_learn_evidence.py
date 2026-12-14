import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import interview as api
from app.interview import learn, learn_evidence as ev
from app.knowledge.schema import InterviewQuestion, SearchResult


def evidence(term, snapshot="fixture", question_id=None):
    return ev.Evidence(question_id or term.lower(), snapshot, term + "是如何工作的？",
                       "rag", "检索", "rag.md",
                       (term + "是一种可说明的检索方法，具体机制需要查看题库。",), .9)


def configure_snapshot(monkeypatch):
    def resolve(snapshot_id):
        if snapshot_id == "retired":
            raise FileNotFoundError
        return SimpleNamespace(snapshot_id=snapshot_id or "fixture")
    monkeypatch.setattr(ev.snapshot_manager, "resolve", resolve)


def test_only_requeries_a_missing_facet_and_keeps_full_scope(monkeypatch):
    configure_snapshot(monkeypatch)
    calls = []
    def retrieve(query, **scope):
        calls.append((query, scope))
        return (evidence("GraphRAG"),), True
    monkeypatch.setattr(ev, "retrieve_scope", retrieve)
    run = asyncio.run(ev.collect("GraphRAG 与 BM25 有何区别？", "rag", "fixture", "rag.md"))
    assert run.rounds == 2
    assert run.targeted_query == "BM25"
    assert calls == [
        ("GraphRAG 与 BM25 有何区别？", {"dimension": "rag", "source_file": "rag.md", "snapshot_id": "fixture"}),
        ("BM25", {"dimension": "rag", "source_file": "rag.md", "snapshot_id": "fixture", "keyword_only": True}),
    ]
    assert [f.label for f in run.missing()] == ["BM25"]
    assert len(run.sources) == 1


@pytest.mark.parametrize("query", ["GraphRAG 是什么？", "GraphRAG 和 BM25 有何区别？"])
def test_one_pass_if_simple_or_first_evidence_covers_every_facet(query, monkeypatch):
    configure_snapshot(monkeypatch)
    calls = []
    def retrieve(text, **scope):
        calls.append(text)
        return (evidence("GraphRAG"), evidence("BM25")), False
    monkeypatch.setattr(ev, "retrieve_scope", retrieve)
    result = asyncio.run(ev.collect(query, None, None, None))
    assert calls == [query]
    assert not result.missing()
    assert result.rounds == 1


def test_retired_snapshot_or_wrong_dimension_never_silently_switches(monkeypatch):
    configure_snapshot(monkeypatch)
    first = SearchResult(question_id="q", dimension="rag", source_file="rag.md", score=.9, snapshot_id="fixture")
    wrong = SearchResult(question_id="bad", dimension="rag", source_file="rag.md", score=.9, snapshot_id="other")
    called = []
    monkeypatch.setattr(ev.settings, "KNOWLEDGE_EMBEDDING_BASE_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setattr(ev, "search", lambda *a, **k: [wrong, first])
    def get_question(q, snapshot_id=None):
        called.append((q, snapshot_id))
        return InterviewQuestion(id=q, question="无关题库内容", dimension="agent", source_file="other.md", expert_answer="其他题")
    monkeypatch.setattr(ev, "get_question", get_question)
    result = asyncio.run(ev.collect("GraphRAG", "rag", "fixture", "rag.md"))
    assert not result.sources
    assert called == [("q", "fixture")]
    with pytest.raises(FileNotFoundError):
        asyncio.run(ev.collect("GraphRAG", "rag", "retired", "rag.md"))


def test_nonlocal_embedding_config_is_not_called(monkeypatch):
    configure_snapshot(monkeypatch)
    monkeypatch.setattr(ev.settings, "KNOWLEDGE_EMBEDDING_BASE_URL", "https://nonlocal.invalid/v1")
    def do_not_send(*args, **kwargs):
        raise AssertionError("query forwarded to nonlocal embedding")
    monkeypatch.setattr(ev, "search", do_not_send)
    monkeypatch.setattr(ev, "search_keywords", lambda *a, **k: [])
    run = asyncio.run(ev.collect("GraphRAG", None, None, None))
    assert run.keywords_only and run.rounds == 1


def test_malformed_plan_cannot_generate_a_second_query(monkeypatch):
    configure_snapshot(monkeypatch)
    query = "GraphRAG 与 BM25 有何区别？"
    monkeypatch.setattr(ev, "plan_facets", lambda _: ev.CoveragePlan((ev.Facet("secrets", ("secrets",)),)))
    calls = []
    def retrieve(text, **scope):
        calls.append(text)
        return (), True
    monkeypatch.setattr(ev, "retrieve_scope", retrieve)
    run = asyncio.run(ev.collect(query, None, None, None))
    assert run.planner_fallback and calls == [query]


def test_cancellation_never_starts_a_redo(monkeypatch):
    configure_snapshot(monkeypatch)
    entered = asyncio.Event()
    calls = []
    async def fake_thread(func, query, **scope):
        calls.append(query)
        entered.set()
        await asyncio.Event().wait()
    monkeypatch.setattr(ev.asyncio, "to_thread", fake_thread)
    async def exercise():
        job = asyncio.create_task(ev.collect("BM25 与 GraphRAG 有何区别？", None, None, None))
        await entered.wait()
        job.cancel()
        with pytest.raises(asyncio.CancelledError):
            await job
    asyncio.run(exercise())
    assert len(calls) == 1


def test_retrieval_deadline_applies_without_new_search(monkeypatch):
    configure_snapshot(monkeypatch)
    monkeypatch.setattr(ev, "ROUND_TIMEOUT", 0.01)
    async def fake_thread(*args, **kwargs):
        await asyncio.sleep(1)
    monkeypatch.setattr(ev.asyncio, "to_thread", fake_thread)
    result = asyncio.run(ev.collect("GraphRAG 与 BM25 有何区别？", None, None, None))
    assert result.timed_out and result.rounds == 1 and not result.sources


def test_only_exact_quotes_and_known_ids_admitted_partial_is_explicit():
    known = evidence("GraphRAG")
    known = replace(known, excerpts=known.excerpts + ("这里是跟具体主题无关的样板说明。",))
    plan = ev.plan_facets("GraphRAG 与 BM25 有何区别？")
    run = ev.EvidenceRun(plan, (known,), 2, "fixture", False, False, "BM25")
    raw = json.dumps({"claims": [
        {"facet": 1, "source": 4242, "claim": "不存在引用", "quote": known.excerpts[0]},
        {"facet": 1, "source": 1, "claim": "伪造引文", "quote": "在资料中不存在的凭空句子"},
        {"facet": 2, "source": 1, "claim": "不能引用不覆盖这个方面的来源", "quote": known.excerpts[0]},
        {"facet": 1, "source": 1, "claim": "同文档的无关引文", "quote": known.excerpts[1]},
        {"facet": 1, "source": 1, "claim": "GraphRAG 是检索方法。", "quote": known.excerpts[0]},
    ]})
    answer, citations, count = ev.render_anchored(raw, run)
    assert count == 1 and len(citations) == 1
    assert citations[0]["question_id"] == known.question_id
    assert citations[0]["excerpt"] == known.excerpts[0]
    assert "尚未找到足够证据**：BM25" in answer and "伪造引文" not in answer and "不存在引用" not in answer
    assert "同文档的无关引文" not in answer
    assert ev.render_anchored("{malformed", run)[1:] == ([], 0)
    assert not ev._has_anchor("graphrag", "rag")


def test_api_focus_refuses_unanswerable_without_model_or_ordinary_tools(monkeypatch):
    configure_snapshot(monkeypatch)
    monkeypatch.setattr(ev, "retrieve_scope", lambda *args, **kwargs: ((), True))
    def prohibited(**kwargs):
        raise AssertionError("absent evidence must not call a model")
    monkeypatch.setattr(learn, "create_chat_model", prohibited)
    app = FastAPI()
    app.include_router(api.router)
    response = TestClient(app).post("/ask/stream", json={"query": "铜质星光协议 and 红色载荷编年表",
                                                       "goal_id": "synthetic", "evidence_mode": "focused"})
    event = next(json.loads(line.removeprefix("data: ")) for line in response.text.splitlines() if '"type": "done"' in line)
    assert event["citations"] == []
    assert event["evidence"]["answer_model_calls"] == 0
    assert event["evidence"]["retrieval_rounds"] == 1
    assert "不足" in event["answer"]


def test_exact_pinned_focus_ignores_agentic_option(monkeypatch):
    from langchain_core.messages import AIMessageChunk
    item = InterviewQuestion(id="exact", question="指定原题", dimension="rag", source_file="r.md", expert_answer="必须是原答案")
    monkeypatch.setattr(learn, "resolve_exact_question", lambda *a: (item, "fixture"))
    def prohibited(*args, **kwargs):
        raise AssertionError("explicit question cannot enter extra-search path")
    monkeypatch.setattr(ev, "collect", prohibited)
    class Stream:
        async def astream(self, _):
            yield AIMessageChunk(content="原题讲解")
    monkeypatch.setattr(learn, "create_chat_model", lambda **_: Stream())
    app = FastAPI()
    app.include_router(api.router)
    response = TestClient(app).post("/ask/stream", json={
        "query": "讲解", "question_id": "exact", "snapshot_id": "fixture", "evidence_mode": "focused",
    })
    assert response.status_code == 200
    assert "原题讲解" in response.text and '"question_ids": ["exact"]' in response.text


def test_explicit_cross_question_phrases_are_not_dropped_by_prompt_prefix():
    plan = ev.plan_facets("分别说明 GraphRAG；三层记忆机制。")
    assert [f.label for f in plan.facets] == ["GraphRAG", "三层记忆机制"]
