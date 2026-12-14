"""真实 FAISS、临时目录和确定的合成向量。测试不读取会话或调用模型。"""

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from langchain_core.embeddings import Embeddings

from app.core import vector_store as vs
from app.core.config import settings
from app.core.embedding_client import Qwen3EmbeddingClient


class StubEmbeddings(Embeddings):
    def __init__(self):
        self.batches = []
        self.queries = []

    def embed_query(self, text):
        self.queries.append(text)
        return [1.0, 0.0]

    def embed_documents(self, texts):
        self.batches.append(texts)
        return [
            [0.0, 1.0] if "无关" in text else
            [0.96, 0.28] if "历史" in text else
            [1.0, 0.0]
            for text in texts
        ]


@pytest.fixture(autouse=True)
def vectors(monkeypatch, tmp_path):
    client = StubEmbeddings()
    monkeypatch.setattr(vs, "VECTOR_STORE_DIR", str(tmp_path / "vectors"))
    monkeypatch.setattr(vs, "_store_cache", {})
    monkeypatch.setattr(vs, "_embeddings", client)
    monkeypatch.setattr(settings, "RAG_SIMILARITY_THRESHOLD", 0.8)
    return client


def pairs(*questions):
    return [
        message
        for question in questions
        for message in [
            {"role": "user", "content": question},
            {"role": "assistant", "content": "回答"},
        ]
    ]


def test_batch_offsets_and_placeholders_are_idempotent(vectors, monkeypatch):
    messages = [{}, {}] + pairs("第一题") + [{}, {}, {}] + pairs("第二题")
    with vs.task_index_lock("goal"):
        assert vs.index_session("s", "goal", messages, start_index=8)
    store = vs.get_vector_store("goal")
    assert set(store.metadata) == {"s_10", "s_15"}
    assert len(vectors.batches) == 1
    assert len(vectors.batches[0]) == 2

    with monkeypatch.context() as patch:
        patch.setattr(store, "save", lambda: pytest.fail("重复内容不应重写索引"))
        assert vs.index_session("s", "goal", messages, start_index=8)
        assert vs.index_session("s", "goal", [{}] + pairs("缺少回复")[:1])
    assert len(vectors.batches) == 1

    assert vs.index_session("s", "goal", pairs("修正问题"), start_index=10)
    assert vs.evict_store("goal", remove_files=False)
    restored = vs.get_vector_store("goal")
    assert restored.vector_store.index.ntotal == 2
    assert {r["user_msg"] for r in restored.search("问题")} == {"修正问题", "第二题"}
    assert json.loads(restored.metadata_path.read_bytes()) == restored.metadata


def test_two_sessions_share_one_task_index_even_on_first_write(vectors):
    start = threading.Barrier(2, timeout=5)

    def write(session):
        start.wait()
        return vs.index_session(session, "goal", pairs(session))

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert all(pool.map(write, ["first", "second"]))
    vs.evict_store("goal", remove_files=False)
    restored = vs.get_vector_store("goal")
    assert restored.vector_store.index.ntotal == len(restored.metadata) == 2
    assert {r["session_id"] for r in restored.search("query")} == {"first", "second"}


def test_clear_waits_for_outstanding_commit_and_invalidates_cached_reference(vectors, monkeypatch):
    started = threading.Event()
    finish = threading.Event()
    embed = vectors.embed_documents

    def blocked(texts):
        started.set()
        assert finish.wait(timeout=5)
        return embed(texts)

    monkeypatch.setattr(vectors, "embed_documents", blocked)
    before = vs.get_vector_store("goal")
    with ThreadPoolExecutor(max_workers=2) as pool:
        write = pool.submit(vs.index_session, "s", "goal", pairs("原问题"))
        assert started.wait(timeout=5)
        clear = pool.submit(vs.evict_store, "goal")
        finish.set()
        assert write.result() and clear.result()

    assert not before.add_session_messages("s", pairs("迟到的写入"))
    assert not before.store_path.exists()
    assert not vs.rag_retrieve("再次查询", "goal")
    assert not vectors.queries


def test_interrupted_commit_keeps_previous_snapshot_in_memory_and_on_disk(monkeypatch):
    assert vs.index_session("s", "goal", pairs("最初的版本"))
    store = vs.get_vector_store("goal")
    before = store.metadata_path.read_bytes()

    def fail_publish(*args):
        raise OSError("模拟提交失败")

    with monkeypatch.context() as patch:
        patch.setattr(vs.os, "replace", fail_publish)
        assert not vs.index_session("s", "goal", pairs("改写", "新增"))
    assert store.metadata_path.read_bytes() == before
    assert [item["user_msg"] for item in store.search("问题")] == ["最初的版本"]
    vs.evict_store("goal", remove_files=False)
    restored = vs.get_vector_store("goal")
    assert restored.vector_store.index.ntotal == 1
    assert restored.metadata["s_0"]["user_msg"] == "最初的版本"
    assert vs.index_session("s", "goal", pairs("改写", "新增"))
    assert restored.vector_store.index.ntotal == 2


def test_legacy_index_random_document_ids_and_stale_metadata(vectors):
    path = Path(vs.VECTOR_STORE_DIR) / "goal"
    old = vs._get_faiss().from_texts(
        ["User: 原问题\nAssistant: 回答"], vectors,
        metadatas=[{"session_id": "s", "msg_idx": 0, "user_msg": "原问题"}],
    )
    old.save_local(str(path), index_name=vs.INDEX_FILE)
    (path / vs.METADATA_FILE).write_text('{"s_0": {}, "s_2": {}}', encoding="utf-8")
    store = vs.get_vector_store("goal")
    assert set(store.metadata) == {"s_0"}
    assert vs.index_session("s", "goal", pairs("修正问题", "旧版丢失的问题"))
    assert store.vector_store.index.ntotal == 2
    assert {r["user_msg"] for r in store.search("查询")} == {"修正问题", "旧版丢失的问题"}


def test_filtering_and_dedup_expand_candidates_with_one_query_embedding(vectors):
    assert vs.index_session("today", "goal", pairs(*[f"当前问题{i}" for i in range(14)]))
    assert not vs.rag_retrieve("问题", "goal", exclude_session="today")
    assert not vectors.queries
    assert vs.index_session("prior", "goal", pairs("历史问题", "历史问题", "无关问题"))
    result = vs.get_vector_store("goal").search("问题", top_k=2, exclude_session="today")
    assert [hit["user_msg"] for hit in result] == ["历史问题"]
    assert vectors.queries == ["问题"]


def test_term_overlap_reranks_ties_without_overriding_distance_threshold():
    assert vs.index_session("s", "goal", pairs("RAG 如何评价", "如何设计缓存", "无关 RAG"))
    hits = vs.get_vector_store("goal").search("rag")
    assert [hit["user_msg"] for hit in hits] == ["RAG 如何评价", "如何设计缓存"]


def test_embedding_timeout_is_scoped_to_conversation_recall(monkeypatch):
    monkeypatch.setattr(vs, "_embeddings", None)
    assert vs._get_embeddings().timeout == vs.CONVERSATION_EMBEDDING_TIMEOUT
    assert vs._get_embeddings().timeout < Qwen3EmbeddingClient().timeout
