"""Offline regressions for indexed substring and cosine retrieval."""

import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

from app.knowledge import search_index
from app.knowledge.repository import KnowledgeRepository
from app.knowledge.retriever import KnowledgeRetriever
from app.knowledge.schema import InterviewQuestion
from app.knowledge.search_index import get_index


def question(qid, text="内容", dimension="rag", **kwargs):
    return InterviewQuestion(
        id=qid, question=text, dimension=dimension, source_file=f"{qid}.md", **kwargs,
    )


class Client:
    def __init__(self, vector=None):
        self.vector = vector

    def embed_query(self, query):
        assert self.vector is not None, "Must not embed if no matching vectors exist"
        return self.vector


def ids(results):
    return [r.question_id for r in results]


@pytest.mark.parametrize("fallback", [False, True])
def test_keyword_substring_coverage_order_filters_and_citations(tmp_path, monkeypatch, fallback):
    if fallback:
        monkeypatch.setattr(search_index, "_substring_index", lambda bodies: None)
    with closing(KnowledgeRepository(tmp_path / "kw.db", snapshot_id="A")) as repo:
        repo.replace_all([
            question("z", "GraphRAG", expert_answer="上下文记忆与记忆设计"),
            question("b", "RAG", tags=["记忆"]),
            question("x", "rag", tags=["记忆"]),
            question("a", "记忆", dimension="other"),
            question("h", "Plan-and-Execute"),
            question("n", "Plan and Execute"),
        ])
        retriever = KnowledgeRetriever(repo, Client())
        rows = retriever._search_fts("记忆 RAG", "rag", 10)
        assert ids(rows) == ["z", "b", "x"]
        assert [r.score for r in rows] == [1.0, 1.0, 0.5]
        assert (rows[0].content, rows[0].source_file, rows[0].snapshot_id) == (
            "GraphRAG", "z.md", "A",
        )
        assert ids(retriever.search("记忆 RAG", threshold=0.5)) == ["z", "b"]
        assert ids(retriever.search("Plan-and-Execute")) == ["h"]
        assert ids(retriever.search("记忆", "other")) == ["a"]
        assert not retriever.search("单")


def test_cosine_dimension_zero_threshold_and_stable_order(tmp_path):
    with closing(KnowledgeRepository(tmp_path / "vec.db")) as repo:
        vectors = {"z": [1, 0], "a": [2, 0], "x": [0, 0], "y": [1], "q": [-1, 0]}
        repo.replace_all(
            [question(k) for k in vectors] + [question("empty", dimension="other")],
            vectors,
        )
        retriever = KnowledgeRetriever(repo, Client([1, 0]))
        assert ids(retriever.search("", limit=10)) == ["z", "a", "x", "y"]
        assert ids(retriever.search("", limit=1, threshold=1)) == ["z"]
        assert ids(retriever.search("", threshold=-1)) == ["z", "a", "x", "y", "q"]
        assert not KnowledgeRetriever(repo, Client()).search("", dimension="other")
        zero = KnowledgeRetriever(repo, Client([0, 0]))
        assert ids(zero.search("")) == list(vectors)
        assert not zero.search("", threshold=0.001)
        assert not KnowledgeRetriever(repo, Client([1, 2, 3])).search("", threshold=0.05)


def test_threshold_boundary_matches_original_scalar_cosine(tmp_path):
    with closing(KnowledgeRepository(tmp_path / "edge.db")) as repo:
        for width in (5, 17, 22):
            v = [1.0] * width
            repo.replace_all([question("edge")], {"edge": v})
            retriever = KnowledgeRetriever(repo, Client(v))
            expected = retriever._cosine(v, v) >= 1
            assert bool(retriever.search("", threshold=1)) == expected


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
def test_revision_cache_cross_connection_writes_and_rollback(tmp_path, journal):
    db = tmp_path / "revision.db"
    with closing(KnowledgeRepository(db)) as repo:
        repo.conn.execute(f"PRAGMA journal_mode={journal}")
        repo.replace_all([question("a", "旧题")], {"a": [1, 0]})
        old = get_index(repo)
        retriever = KnowledgeRetriever(repo, Client([1, 0]))
        assert ids(retriever.search("", threshold=0.5)) == ["a"]
        with closing(KnowledgeRepository(db)) as writer:
            assert get_index(writer) is old
            writer.upsert(question("b", "新题"), [1, 0])
            assert ids(KnowledgeRetriever(writer, Client([1, 0])).search("")) == ["a", "b"]
            assert not retriever._search_fts("新题", None, 5)
            writer.conn.rollback()
            assert ids(retriever.search("")) == ["a"]
            writer.replace_all([question("c", "新题")], {"c": [0, 1]})
        assert get_index(repo) is not old
        assert not retriever.search("", threshold=0.5)
        assert ids(retriever._search_fts("新题", None, 5)) == ["c"]
        assert not retriever._search_fts("旧题", None, 5)
        repo.replace_all([question("d", "重建")], {"d": [1, 0]})
        assert ids(retriever.search("", threshold=0.5)) == ["d"]


def test_paths_snapshots_and_atomic_replacement_are_isolated(tmp_path):
    original = tmp_path / "old.db"
    replacement = tmp_path / "new.db"
    with closing(KnowledgeRepository(original, "one")) as old:
        old.replace_all([question("archive", "记忆")])
        with closing(KnowledgeRepository(original, "two")) as other:
            assert get_index(old) is not get_index(other)
            assert KnowledgeRetriever(other, Client()).search("记忆")[0].snapshot_id == "two"
        with closing(KnowledgeRepository(replacement, "one")) as new:
            new.replace_all([question("fresh", "记忆")])
            assert get_index(old) is not get_index(new)
        os.replace(replacement, original)
        assert ids(KnowledgeRetriever(old, Client()).search("记忆")) == ["archive"]
        with closing(KnowledgeRepository(original, "one")) as current:
            assert ids(KnowledgeRetriever(current, Client()).search("记忆")) == ["fresh"]


def test_shared_index_concurrent_searches_use_per_request_connections(tmp_path):
    db = tmp_path / "shared.db"
    with closing(KnowledgeRepository(db)) as repo:
        repo.replace_all([question("a", "GraphRAG"), question("b", "RAG")],
                         {"a": [1, 0], "b": [0, 1]})
        expected = get_index(repo)

    def run(i):
        with closing(KnowledgeRepository(db)) as reader:
            assert get_index(reader) is expected
            retriever = KnowledgeRetriever(reader, Client([i % 2, 1 - i % 2]))
            return ids(retriever.search("RAG", limit=1))

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(run, range(12))) == [["b"], ["a"]] * 6
