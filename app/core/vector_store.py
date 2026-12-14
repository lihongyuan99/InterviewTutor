"""按目标隔离的对话记忆。向量检索和题库共用 Qwen3 客户端，索引独立。"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)
VECTOR_STORE_DIR = "memory/vector_store"
INDEX_FILE = "faiss_index"
METADATA_FILE = "metadata.json"
# 对话召回位于首 token 的关键路径，不沿用批量构建题库的超时。
CONVERSATION_EMBEDDING_TIMEOUT = 3.0

_faiss = None
_embeddings = None
_store_cache: dict[str, ConversationVectorStore] = {}
_locks: dict[str, threading.RLock] = {}
_locks_guard = threading.Lock()


def task_index_lock(task_id: str) -> threading.RLock:
    """同一进程内，同一目标的索引、检索和清除共用可重入锁。"""
    key = task_id or "default"
    with _locks_guard:
        if key not in _locks:
            _locks[key] = threading.RLock()
        return _locks[key]


def _task_path(task_id: str) -> Path:
    # 读取和清空只能作用于索引根目录的单个子目录。
    if not task_id or task_id in {".", ".."} or "/" in task_id or "\\" in task_id:
        raise ValueError("无效的向量记忆目标")
    path = Path(VECTOR_STORE_DIR) / task_id
    if path.is_symlink():
        raise ValueError("无效的向量记忆目录")
    return path


def _get_embeddings():
    global _embeddings
    if _embeddings is None:
        from app.core.embedding_client import Qwen3EmbeddingClient
        _embeddings = Qwen3EmbeddingClient(timeout=CONVERSATION_EMBEDDING_TIMEOUT)
    return _embeddings


def _get_faiss():
    global _faiss
    if _faiss is None:
        from langchain_community.vectorstores import FAISS
        _faiss = FAISS
    return _faiss


def _snapshot_name(payload: bytes) -> str:
    """metadata.json 兼作提交指针，完整字节的摘要对应唯一的一对索引文件。"""
    return f"{INDEX_FILE}-{hashlib.sha256(payload).hexdigest()}"


def _terms(text: str) -> set[str]:
    """保留技术名词和中文双字词，用于语义分数接近时的重排。"""
    return set(re.findall(r"[a-z][a-z0-9_+#.-]+", text.lower())) | set(
        re.findall(r"(?=([一-鿿]{2}))", text)
    )


class ConversationVectorStore:
    def __init__(self, task_id: Optional[str] = None):
        self.task_id = task_id or "default"
        self.store_path = _task_path(self.task_id)
        self.metadata_path = self.store_path / METADATA_FILE
        self.lock = task_index_lock(self.task_id)
        self.vector_store = None
        self.metadata: dict[str, dict] = {}
        self._doc_ids: dict[str, str] = {}  # 老索引的实际 FAISS 文档 ID 是随机 UUID
        self._snapshot: Optional[str] = None
        self._load_failed = False
        self._evicted = False

    @staticmethod
    def _doc_id(session_id: str, msg_idx: int) -> str:
        return f"{session_id}_{msg_idx}"

    @staticmethod
    def _hash_content(content: str) -> str:
        return hashlib.md5(content.encode()).hexdigest()[:8]

    def load(self) -> bool:
        """兼容旧版固定文件名。从实际文档校准去重表，避免漏写旧版丢失的条目。"""
        with self.lock:
            if self._evicted:
                return False
            try:
                name = INDEX_FILE
                if self.metadata_path.exists():
                    candidate = _snapshot_name(self.metadata_path.read_bytes())
                    if (self.store_path / f"{candidate}.faiss").exists():
                        name = candidate
                elif not (self.store_path / f"{name}.faiss").exists():
                    return False
                store = _get_faiss().load_local(
                    str(self.store_path), _get_embeddings(), index_name=name,
                    allow_dangerous_deserialization=True,
                )
                metadata, doc_ids = {}, {}
                for row in range(store.index.ntotal):
                    actual = store.index_to_docstore_id[row]
                    meta = store.docstore.search(actual).metadata
                    key = self._doc_id(meta["session_id"], meta["msg_idx"])
                    metadata[key] = meta
                    doc_ids[key] = actual
                if len(metadata) != store.index.ntotal or len(metadata) != len(store.index_to_docstore_id):
                    raise ValueError("向量索引与文档数量不一致")
                self.vector_store = store
                self.metadata, self._doc_ids = metadata, doc_ids
                self._snapshot = name
                self._load_failed = False
                return True
            except Exception:
                self._load_failed = True
                logger.exception("读取向量记忆失败，保留原有索引")
                return False

    def _remove_snapshot(self, name: str) -> None:
        for extension in ("faiss", "pkl"):
            try:
                (self.store_path / f"{name}.{extension}").unlink(missing_ok=True)
            except OSError:
                logger.warning("无法清理已过期的向量索引", exc_info=True)

    def save(self) -> bool:
        """先写新版本的两份文件，最后原子切换 metadata，失败时旧版保持可读。"""
        with self.lock:
            if self.vector_store is None or self._evicted or self._load_failed:
                return False
            payload = json.dumps(self.metadata, ensure_ascii=False).encode("utf-8")
            name = _snapshot_name(payload)
            if name == self._snapshot:
                return True
            staged = self.metadata_path.with_suffix(".tmp")
            try:
                if self.vector_store.index.ntotal != len(self.metadata):
                    raise ValueError("向量索引与文档数量不一致")
                self.store_path.mkdir(parents=True, exist_ok=True)
                self.vector_store.save_local(str(self.store_path), index_name=name)
                staged.write_bytes(payload)
                os.replace(staged, self.metadata_path)
            except Exception:
                self._remove_snapshot(name)
                logger.exception("写入向量记忆失败，保留原有索引")
                return False
            old, self._snapshot = self._snapshot, name
            if old:
                self._remove_snapshot(old)
            return True

    def _commit(self, session_id: str, pairs, topic: Optional[str]) -> bool:
        """批量嵌入本次新增或改写的对话，失败时恢复上一次提交。"""
        with self.lock:
            if self._evicted or self._load_failed:
                return False
            texts, metadata, ids = [], [], []
            for idx, user, assistant in pairs:
                if not user.strip() or not assistant.strip():
                    continue
                key = self._doc_id(session_id, idx)
                text = f"User: {user}\nAssistant: {assistant}"
                digest = self._hash_content(text)
                if self.metadata.get(key, {}).get("content_hash") == digest:
                    continue
                texts.append(text)
                ids.append(key)
                metadata.append({
                    "session_id": session_id,
                    "msg_idx": idx,
                    "user_msg": user[:500],
                    "assistant_msg": assistant[:500],
                    "topic": topic or "General",
                    "created_at": datetime.now().isoformat(),
                    "content_hash": digest,
                })
            if not texts:
                return True

            try:
                client = _get_embeddings()
                vectors = client.embed_documents(texts)
                if len(vectors) != len(texts):
                    raise ValueError("嵌入数量与输入数量不一致")
            except Exception:
                logger.warning("对话嵌入失败，等待下次重试", exc_info=True)
                return False

            try:
                embedded = list(zip(texts, vectors))
                if self.vector_store is None:
                    self.vector_store = _get_faiss().from_embeddings(
                        embedded, client, metadatas=metadata, ids=ids,
                    )
                else:
                    replaced = [self._doc_ids[key] for key in ids if key in self._doc_ids]
                    if replaced:
                        self.vector_store.delete(ids=replaced)
                    self.vector_store.add_embeddings(embedded, metadatas=metadata, ids=ids)
                self.metadata.update(zip(ids, metadata))
                self._doc_ids.update(zip(ids, ids))
                if self.save():
                    return True
            except Exception:
                logger.exception("更新向量索引失败")

            # FAISS 可能已完成向量写入，却在文档写入或磁盘提交时失败。
            self.vector_store = None
            self.metadata, self._doc_ids = {}, {}
            if self._snapshot:
                self.load()
            return False

    def add_conversation_pair(
        self, session_id: str, user_msg: str, assistant_msg: str, msg_idx: int,
        topic: Optional[str] = None,
    ) -> bool:
        return self._commit(session_id, [(msg_idx, user_msg, assistant_msg)], topic)

    def add_session_messages(
        self, session_id: str, messages: list[dict[str, Any]], topic: Optional[str] = None,
        *, start_index: int = 0,
    ) -> bool:
        # 关闭记忆等场景的占位符保留原始下标，不跨越占位拼接问答。
        pairs = (
            (start_index + idx, user.get("content") or "", assistant.get("content") or "")
            for idx, (user, assistant) in enumerate(zip(messages, messages[1:]))
            if user.get("role") == "user" and assistant.get("role") == "assistant"
        )
        return self._commit(session_id, pairs, topic)

    def search(
        self, query: str, top_k: int = 3, exclude_session: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        from app.core.config import settings

        if not query.strip() or top_k <= 0:
            return []
        with self.lock:
            if self._evicted or (self.vector_store is None and not self.load()):
                return []
            if exclude_session and all(m["session_id"] == exclude_session for m in self.metadata.values()):
                return []
            try:
                vector = _get_embeddings().embed_query(query)
                total = self.vector_store.index.ntotal
                threshold = settings.RAG_SIMILARITY_THRESHOLD
                # 过滤当前会话或去重后不足 K 条，复用同一份查询向量扩大候选集。
                count = min(total, 3 * top_k)
                candidates = {}
                while count:
                    hits = self.vector_store.similarity_search_with_score_by_vector(vector, k=count)
                    for doc, score in hits:
                        meta = doc.metadata
                        if float(score) > threshold or meta["session_id"] == exclude_session:
                            continue
                        key = meta.get("content_hash") or self._hash_content(doc.page_content)
                        candidates.setdefault(key, (doc, float(score)))
                    if len(candidates) >= top_k or count >= total or not hits or hits[-1][1] > threshold:
                        break
                    count = min(total, count * 2)

                terms = _terms(query)

                def rank(hit):
                    doc, distance = hit
                    meta = doc.metadata
                    coverage = len(terms & _terms(meta.get("user_msg", ""))) / max(len(terms), 1)
                    # 轻微奖励术语匹配，距离相同时优先新近片段。阈值始终使用原始平方 L2。
                    return (0.05 * coverage - distance, meta.get("created_at", ""))

                results = []
                for doc, score in sorted(candidates.values(), key=rank, reverse=True)[:top_k]:
                    meta = doc.metadata
                    results.append({
                        "content": doc.page_content, "score": score,
                        "session_id": meta["session_id"], "topic": meta.get("topic", "General"),
                        "user_msg": meta.get("user_msg", ""), "assistant_msg": meta.get("assistant_msg", ""),
                    })
                return results
            except Exception:
                logger.warning("对话召回失败", exc_info=True)
                return []

    def clear(self) -> None:
        with self.lock:
            if self.store_path.exists():
                shutil.rmtree(self.store_path)
            self.vector_store = None
            self.metadata, self._doc_ids = {}, {}
            self._snapshot = None
            self._load_failed = False


def get_vector_store(task_id: str) -> ConversationVectorStore:
    task_id = task_id or "default"
    with task_index_lock(task_id):
        if task_id not in _store_cache:
            store = ConversationVectorStore(task_id)
            store.load()
            _store_cache[task_id] = store
        return _store_cache[task_id]


def rag_retrieve(
    query: str, task_id: str, top_k: int = 3, exclude_session: Optional[str] = None,
) -> str:
    store = get_vector_store(task_id)
    if store.vector_store is None:
        return ""
    results = store.search(query, top_k=top_k, exclude_session=exclude_session)
    output_lines = []
    for idx, result in enumerate(results, 1):
        # FAISS 返回平方 L2，单位向量的余弦相似度为 1 - d² / 2。
        similarity = max(0.0, 1.0 - result["score"] / 2.0)
        output_lines.append(
            f"--- 相关片段 {idx} (相关度: {similarity:.2f}, 主题: {result['topic']}) ---\n{result['content']}\n"
        )
    return "\n".join(output_lines)


def index_session(
    session_id: str, task_id: str, messages: list[dict[str, Any]], topic: Optional[str] = None,
    *, start_index: int = 0,
) -> bool:
    """对话切片中的原始下标通过 start_index 保留，用于增量写入和失败重试。"""
    with task_index_lock(task_id):
        return get_vector_store(task_id).add_session_messages(
            session_id, messages, topic, start_index=start_index,
        )


def evict_store(task_id: str, remove_files: bool = True) -> bool:
    """逐出某目标的进程内向量库缓存，可选删除磁盘索引。"""
    with task_index_lock(task_id):
        path = _task_path(task_id)
        removed = remove_files and path.exists()
        if removed:
            shutil.rmtree(path)
        store = _store_cache.pop(task_id, None)
        if isinstance(store, ConversationVectorStore):
            store._evicted = True
            store.vector_store = None
            store.metadata.clear()
        return store is not None or removed
