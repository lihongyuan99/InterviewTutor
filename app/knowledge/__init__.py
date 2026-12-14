"""面试知识库模块。"""

from app.knowledge.indexer import EmbeddingClient, KnowledgeIndexer
from app.knowledge.parser import KnowledgeParser, parse_knowledge_dir
from app.knowledge.repository import KnowledgeRepository
from app.knowledge.retriever import KnowledgeRetriever
from app.knowledge.schema import InterviewQuestion, KnowledgeChunk, SearchResult
from app.knowledge.service import (
    build_index,
    get_question,
    parse_knowledge,
    search,
    search_keywords,
)
from app.knowledge.snapshot import get_active_snapshot, snapshot_manager

__all__ = [
    "KnowledgeParser",
    "parse_knowledge_dir",
    "KnowledgeRepository",
    "KnowledgeIndexer",
    "EmbeddingClient",
    "KnowledgeRetriever",
    "InterviewQuestion",
    "KnowledgeChunk",
    "SearchResult",
    "parse_knowledge",
    "build_index",
    "get_active_snapshot",
    "snapshot_manager",
    "get_question",
    "search",
    "search_keywords",
]
