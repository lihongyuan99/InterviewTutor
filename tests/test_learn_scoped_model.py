import json
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessageChunk

from app.api import interview as api
from app.core.llm_settings import ProviderConfig
from app.core.tutor_options import TutorInvocation, visible_invocation
from app.interview import learn


def test_knowledge_model_is_per_request_scoped_and_validated(monkeypatch):
    model = ProviderConfig(id="test", name="Test", active_model="alt", models=[{"id": "alt", "name": "Alt"}])
    observed = []

    class Fake:
        async def astream(self, _):
            yield AIMessageChunk(content="合成测试回复 [1]")

    def create_model(**options):
        override = visible_invocation(options.get("role", "general"))
        observed.append(override.provider.active_model if override else "default")
        return Fake()

    async def validate(options):
        if options.revision == "f" * 32:
            raise ValueError("模型版本已变更")
        return TutorInvocation(model, None, None)

    monkeypatch.setattr(api, "validate_tutor_options", validate)
    monkeypatch.setattr(learn, "_retrieve", lambda *_: [SimpleNamespace(question_id="q", snapshot_id="s", score=0.9)])
    monkeypatch.setattr(learn, "get_question", lambda *a, **k: SimpleNamespace(
        id="q", question="测试题", expert_answer="测试答案", gap_analysis="", dimension_label="概念",
        dimension="intro", source_file="intro.md",
    ))
    monkeypatch.setattr(learn, "create_chat_model", create_model)
    app = FastAPI()
    app.include_router(api.router)
    client = TestClient(app)
    assert client.post("/ask/stream", json={"query": "测试", "model_selection": {"model_id": "alt", "revision": "f"*32}}).status_code == 409
    assert observed == []
    for selection in ({"model_id": "alt", "revision": "a"*32}, None):
        response = client.post("/ask/stream", json={"query": "测试", "model_selection": selection})
        assert response.status_code == 200
        assert "合成测试回复" in response.text and "intro.md" in response.text
    assert observed == ["alt", "default"]


def test_embedding_connection_failure_uses_pinned_keyword_sources(monkeypatch):
    from requests import ConnectionError
    from app.knowledge.indexer import EmbeddingClient

    def unavailable(self, query):
        raise ConnectionError("unreachable fixture host")
    monkeypatch.setattr(EmbeddingClient, "embed_query", unavailable)

    prompts = []

    class Fake:
        async def astream(self, messages):
            prompts.append(messages[0].content)
            yield AIMessageChunk(content="查看题库原文 [1]")

    monkeypatch.setattr(learn, "create_chat_model", lambda **kw: Fake())
    app = FastAPI()
    app.include_router(api.router)
    response = TestClient(app).post("/ask/stream", json={"query": "GraphRAG"})
    assert response.status_code == 200
    assert "语义检索暂不可用，已切换关键词检索" in response.text
    events = [json.loads(line.removeprefix("data: ")) for line in response.text.splitlines() if line.startswith("data: ")]
    first = next(event for event in events if event["type"] == "done")["citations"][0]
    assert first["snapshot_id"] == "bundled" and first["question_id"] and first["source_file"].endswith(".md")
    assert "[1]" in prompts[0] and "GraphRAG" in prompts[0]
    assert "unreachable fixture host" not in response.text


def test_pinned_question_is_exact_ignores_retrieval_and_rejects_old_snapshot(monkeypatch):
    from app.knowledge.schema import InterviewQuestion

    only = InterviewQuestion(id="only", question="这道原题", dimension="rag", dimension_label="检索",
                             source_file="rag.md", expert_answer="这道原题唯一答案")
    def resolve(question_id, snapshot_id):
        if snapshot_id == "retired":
            raise FileNotFoundError
        return (only if question_id == "only" else None, snapshot_id or "bundled")
    monkeypatch.setattr(learn, "resolve_exact_question", resolve)
    def no_retrieval(*args):
        raise AssertionError("pinned question must never call search or embeddings")
    monkeypatch.setattr(learn, "_retrieve_for_stream", no_retrieval)
    generated = []

    class Fake:
        async def astream(self, messages):
            generated.append(messages[0].content)
            yield AIMessageChunk(content="来自指定原题 [1]")
    monkeypatch.setattr(learn, "create_chat_model", lambda **kw: Fake())
    app = FastAPI()
    app.include_router(api.router)
    client = TestClient(app)
    start = {"query": "讲解", "goal_id": "goal", "question_id": "only", "snapshot_id": "bundled"}
    assert client.post("/ask/stream", json={**start, "snapshot_id": "retired"}).status_code == 410
    assert client.post("/ask/stream", json={**start, "question_id": "unknown"}).status_code == 404
    assert client.post("/ask/stream", json={**start, "source_file": "another.md"}).status_code == 404
    assert client.post("/ask/stream", json={**start, "messages": ["DO NOT SEND"], "attachments": ["secret"]}).status_code == 422
    assert generated == []
    success = client.post("/ask/stream", json=start)
    events = [json.loads(line.removeprefix("data: ")) for line in success.text.splitlines() if line.startswith("data: ")]
    done = next(e for e in events if e["type"] == "done")
    assert done["question_ids"] == ["only"]
    assert done["citations"][0]["snapshot_id"] == "bundled"
    assert "这道原题唯一答案" in generated[0]


def test_practice_uses_exact_cited_snapshot_without_a_model(tmp_path, monkeypatch):
    from app.knowledge.repository import KnowledgeRepository

    repo = KnowledgeRepository(snapshot_id="bundled")
    try:
        question = repo.list_all()[0]
    finally:
        repo.close()
    monkeypatch.chdir(tmp_path)
    app = FastAPI()
    app.include_router(api.router)
    client = TestClient(app)
    target = {"question_id": question.id, "snapshot_id": "bundled", "mode": "practice"}
    assert client.post("/start", json={**target, "snapshot_id": "retired"}).status_code == 404
    assert client.post("/start", json={**target, "mode": "diagnostic"}).status_code == 422
    result = client.post("/start", json=target)
    assert result.status_code == 200
    session = result.json()
    assert session["question_id"] == question.id
    assert session["question"] == question.question
    assert session["knowledge_snapshot_id"] == "bundled"
    restored = client.get("/session/" + session["session_id"]).json()
    assert restored["knowledge_snapshot_id"] == "bundled"
    assert restored["question_id"] == question.id
