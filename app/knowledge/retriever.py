"""面试知识库双通道混合检索。

通道一：SQLite FTS5 全文检索（精确/关键词匹配）。
通道二：Embedding 向量检索（语义匹配）。

两条通道结果合并去重：向量结果优先（语义更准），双通道同时命中则
提升分数，最终返回 Top-K。

每条结果必须携带题目 ID 与来源，方便回答引用与离线评估（Handoff §8）。
"""

from __future__ import annotations

import math
import re
from typing import List, Optional

from app.knowledge.indexer import EmbeddingClient
from app.knowledge.repository import KnowledgeRepository
from app.knowledge.schema import SearchResult
from app.knowledge.search_index import SearchIndex, get_index


class KnowledgeRetriever:
    """知识库检索器。"""

    def __init__(
        self,
        repository: Optional[KnowledgeRepository] = None,
        client: Optional[EmbeddingClient] = None,
    ):
        self.repo = repository or KnowledgeRepository()
        self.client = client or EmbeddingClient()

    def search(
        self,
        query: str,
        dimension: Optional[str] = None,
        limit: int = 5,
        threshold: float = 0.0,
    ) -> List[SearchResult]:
        """双通道检索，返回 Top-K 结果。"""
        index = get_index(self.repo)
        fts = self._search_fts(query, dimension=dimension, limit=limit * 3, index=index)
        emb = self._search_embedding(
            query, dimension=dimension, limit=limit * 3, threshold=threshold, index=index
        )

        # 关键词通道分数折扣：避免「精确命中一个词」压过「语义强相关」。
        # embedding 语义匹配对中文更可靠，作为主通道。
        _KEYWORD_DISCOUNT = 0.6

        merged: dict = {}
        # 向量结果优先
        for r in emb:
            merged[r.question_id] = r
        # 关键词结果补充，双命中提升分数
        for r in fts:
            if r.question_id in merged:
                existing = merged[r.question_id]
                existing.score = min(1.0, existing.score * 1.1 + r.score * 0.1)
            else:
                r.score = r.score * _KEYWORD_DISCOUNT
                merged[r.question_id] = r

        ranked = sorted(merged.values(), key=lambda r: -r.score)
        # 统一 threshold 过滤：对合并后的最终结果也做分数门槛，
        # 避免关键词通道的兜底结果在无相关查询时也混入。
        if threshold > 0:
            ranked = [r for r in ranked if r.score >= threshold]
        return ranked[:limit]

    def search_keywords(
        self, query: str, dimension: Optional[str] = None, limit: int = 5, threshold: float = 0.0,
    ) -> List[SearchResult]:
        """Rank only local question-bank keyword matches, with pinned provenance."""
        return [row for row in self._search_fts(query, dimension, limit) if row.score >= threshold]

    def _rank(self, index: SearchIndex, scored, limit: int) -> List[SearchResult]:
        # Explicit row order also resolves ties when FTS postings arrive out of order.
        scored.sort(key=lambda item: (-item[1], item[0]))
        return [
            SearchResult(**index.documents[i], score=score, snapshot_id=self.repo.snapshot_id)
            for i, score in scored[:limit]
        ]

    def _search_fts(
        self, query: str, dimension: Optional[str], limit: int,
        *, index: Optional[SearchIndex] = None,
    ) -> List[SearchResult]:
        """FTS5 只找子串命中的行；保持原有关键词覆盖率，避免 BM25 改变阈值。"""
        keywords = self._extract_keywords(query)
        if not keywords:
            return []
        index = index or get_index(self.repo)
        scored = [
            (i, hits / len(keywords))
            for i, hits in index.keyword_hits(keywords).items()
            if hits and (not dimension or index.documents[i]["dimension"] == dimension)
        ]
        return self._rank(index, scored, limit)

    def _search_embedding(
        self, query: str, dimension: Optional[str], limit: int, threshold: float,
        *, index: Optional[SearchIndex] = None,
    ) -> List[SearchResult]:
        index = index or get_index(self.repo)
        positions = [
            i for i in index.embedded
            if not dimension or index.documents[i]["dimension"] == dimension
        ]
        if not positions:
            return []
        vector = self.client.embed_query(query)
        scores = index.similarities(vector)
        scored = []
        for i in positions:
            score = float(scores[i])
            # Normalization can shift a score by a few ulps. Only at the cutoff
            # repeat the original scalar comparison, not a looser threshold.
            if (score or threshold) and abs(score - threshold) <= 1e-12:
                score = self._cosine(vector, index.embedded[i].tolist())
            if score >= threshold:
                scored.append((i, score))
        return self._rank(index, scored, limit)

    # ---- 工具方法 ----

    @staticmethod
    def _extract_keywords(text: str) -> List[str]:
        """从查询中提取关键词。

        英文/数字词整体保留（如 ReAct、Plan-and-Execute、RAG）；
        中文用 jieba 分词，过滤虚词与单字，得到有语义边界的关键词。
        相比旧版 2-gram 滑窗，jieba 按词边界切分，避免「怎么做红烧肉」
        被切成「么做」「做红」这类跨词边界的噪声词。
        """
        keywords: List[str] = []
        stopwords = {
            "怎么", "如何", "什么", "为什么", "哪些", "一个", "进行", "可以",
            "这个", "那个", "的", "了", "是", "在", "有", "和", "与", "或",
            "做", "么", "样", "怎", "帮", "我", "写", "首", "诗", "呢", "啊",
            "吗", "吧", "你", "他", "她", "它", "们", "就", "都", "还", "也",
        }

        # 1) 英文/数字词整体保留
        keywords.extend(re.findall(r"[A-Za-z][A-Za-z0-9\-]*", text))

        # 2) 中文用 jieba 分词（精确模式）
        try:
            import jieba

            zh_segments = re.findall(r"[\u4e00-\u9fff]+", text)
            for seg in zh_segments:
                keywords.extend(jieba.lcut(seg))
        except ImportError:
            # jieba 是正式依赖；精简环境缺失时保留清理后的连续语义片段，
            # 不再退回会制造「么做」「做红」等跨词边界噪声的滑窗 2-gram。
            boundary_fillers = ("为什么", "怎么", "如何", "什么", "哪些", "这个", "那个", "帮", "我", "你", "做", "写", "的", "了", "是", "吗", "呢", "啊", "吧")
            zh_segments = re.findall(r"[\u4e00-\u9fff]+", text)
            for seg in zh_segments:
                changed = True
                while changed and seg:
                    changed = False
                    for filler in boundary_fillers:
                        if seg.startswith(filler):
                            seg = seg[len(filler) :]
                            changed = True
                            break
                        if seg.endswith(filler):
                            seg = seg[: -len(filler)]
                            changed = True
                            break
                if seg:
                    keywords.append(seg)

        # 去重 + 过滤（长度、无意义虚词/单字）
        seen = []
        for kw in keywords:
            kw = kw.strip()
            if len(kw) < 2 or kw in stopwords or kw in seen:
                continue
            seen.append(kw)
        return seen

    @staticmethod
    def _cosine(a: List[float], b: List[float]) -> float:
        if len(a) != len(b):
            return 0.0
        dot = 0.0
        na = 0.0
        nb = 0.0
        for x, y in zip(a, b):
            dot += x * y
            na += x * x
            nb += y * y
        if na == 0.0 or nb == 0.0:
            return 0.0
        return dot / (math.sqrt(na) * math.sqrt(nb))
