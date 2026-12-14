"""Read-only, process-local accelerators. Never alter a published SQLite snapshot."""

from __future__ import annotations

import sqlite3
from collections import Counter, defaultdict
from pathlib import Path
from threading import RLock
from weakref import finalize

import numpy as np
from cachetools import LRUCache

from app.knowledge.repository import KnowledgeRepository


def _revision(repo: KnowledgeRepository):
    """Across short-lived connections, data_version alone is not comparable."""
    if repo.conn.in_transaction or not repo.file_identity:
        return None
    path = repo.db_path.resolve()
    try:
        stat = path.stat()
        if (stat.st_dev, stat.st_ino) != repo.file_identity:
            # An open connection may still point at a replaced file.
            return None
        try:
            wal = Path(f"{path}-wal").stat()
        except FileNotFoundError:
            wal = None
    except OSError:
        return None

    def signature(s):
        return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)

    return path, repo.snapshot_id, signature(stat), signature(wal) if wal else None


def _substring_index(bodies: list[str]):
    # Inserting spaces makes a two-character Chinese word a full trigram.
    # Exact case-sensitive phrases preserve substring and hyphen semantics.
    db = sqlite3.connect(":memory:", check_same_thread=False)
    try:
        db.execute(
            "CREATE VIRTUAL TABLE terms USING fts5("
            "body, content='', tokenize='trigram case_sensitive 1')"
        )
    except sqlite3.OperationalError as exc:
        db.close()
        if "tokenizer" in str(exc).lower() or "no such module" in str(exc).lower():
            return None  # Older SQLite: use the exact coverage scan.
        raise
    with db:
        db.executemany(
            "INSERT INTO terms(rowid, body) VALUES (?, ?)",
            ((i, " ".join(text)) for i, text in enumerate(bodies)),
        )
    return db


class SearchIndex:
    """Row positions align citations, keyword postings and vector scores."""

    def __init__(self, repo: KnowledgeRepository, *, build_fts: bool):
        self.documents = []
        bodies = []
        groups = defaultdict(list)
        rows = repo.conn.execute(
            "SELECT id, dimension, question, expert_answer, tags, source_file, embedding "
            "FROM knowledge ORDER BY rowid"
        )
        self.embedded = {}
        for i, row in enumerate(rows):
            self.documents.append({
                "question_id": row["id"], "dimension": row["dimension"],
                "content": row["question"], "source_file": row["source_file"],
            })
            bodies.append(" ".join((row["question"], row["expert_answer"], row["tags"] or "")))
            if row["embedding"]:
                vec = np.frombuffer(row["embedding"], dtype=np.float32)
                groups[len(vec)].append((i, vec))
                self.embedded[i] = vec

        self._matrices = {}
        for width, group in groups.items():
            positions, vectors = zip(*group)
            matrix = np.asarray(vectors, dtype=np.float64)
            norms = np.linalg.norm(matrix, axis=1, keepdims=True)
            np.divide(matrix, norms, out=matrix, where=norms != 0)
            matrix.setflags(write=False)
            self._matrices[width] = np.asarray(positions), matrix

        self._lock = RLock()
        self._fts = _substring_index(bodies) if build_fts else None
        self._bodies = bodies if self._fts is None else None
        if self._fts is not None:
            finalize(self, self._fts.close)

    def keyword_hits(self, keywords: list[str]) -> dict[int, int]:
        if self._fts is None:
            return {i: sum(kw in text for kw in keywords)
                    for i, text in enumerate(self._bodies)}
        hits = Counter()
        with self._lock:
            for kw in keywords:
                phrase = '"' + " ".join(kw).replace('"', '""') + '"'
                matches = self._fts.execute(
                    "SELECT rowid FROM terms WHERE terms MATCH ?", (phrase,)
                )
                hits.update(i for i, in matches)
        return hits

    def similarities(self, vector: list[float]) -> np.ndarray:
        # Other widths and zero vectors have score zero, not a dropped row.
        scores = np.zeros(len(self.documents))
        group = self._matrices.get(len(vector))
        if group is not None:
            positions, matrix = group
            query = np.asarray(vector, dtype=np.float64)
            norm = np.linalg.norm(query)
            if norm:
                scores[positions] = matrix @ (query / norm)
        return scores


# Keep the active snapshot and two recent revisions; don't retain source DB
# connections, query contents, sessions or uncommitted data.
_indexes = LRUCache(maxsize=3)
_index_lock = RLock()


def get_index(repo: KnowledgeRepository) -> SearchIndex:
    with _index_lock:
        key = _revision(repo)
        if key is None:
            return SearchIndex(repo, build_fts=False)
        if key in _indexes:
            return _indexes[key]
        index = SearchIndex(repo, build_fts=True)
        if key == _revision(repo):
            _indexes[key] = index
        return index
