"""记忆总开关与管理功能的单元测试。

覆盖：设置读写与热切换、关闭后读/写路径行为、
记忆项枚举与删除、清空（含 FAISS 缓存逐出）、API 路由。
LLM 与 Embedding 均通过开关短路或 mock 隔离，不依赖外部服务。
"""

import json
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.messages import HumanMessage, AIMessage, SystemMessage

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import memory_settings as ms
from app.core import memory_manager as mm
from app.core import memory as memory_module
from app.core import context_rag
from app.core import vector_store as vs
from app.api.memory import router as memory_router


# ============================================================
# Fixtures
# ============================================================

@pytest.fixture
def memory_env(tmp_path, monkeypatch):
    """把全部记忆相关路径重定向到 tmp_path，隔离真实 memory/ 目录。"""
    monkeypatch.setattr(ms, "MEMORY_SETTINGS_PATH", tmp_path / "memory_settings.json")
    monkeypatch.setattr(memory_module, "MEMORY_DIR", str(tmp_path / "sessions"))
    monkeypatch.setattr(memory_module, "NOTES_DIR", str(tmp_path / "notes"))
    monkeypatch.setattr(mm, "SESSIONS_DIR", str(tmp_path / "sessions"))
    monkeypatch.setattr(mm, "NOTES_DIR", str(tmp_path / "notes"))
    monkeypatch.setattr(mm, "PROFILE_DIR", str(tmp_path / "learner_profiles"))
    monkeypatch.setattr(mm, "VECTOR_STORE_DIR", str(tmp_path / "vector_store"))
    monkeypatch.setattr(vs, "VECTOR_STORE_DIR", str(tmp_path / "vector_store"))
    for name in ("sessions", "notes", "learner_profiles", "vector_store"):
        (tmp_path / name).mkdir(exist_ok=True)
    return tmp_path


@pytest.fixture
def api_client(memory_env):
    app = FastAPI()
    app.include_router(memory_router, prefix="/api/v1/memory")
    with TestClient(app) as client:
        yield client


def _write_session(session_id: str, *, summary="旧摘要", cursor=4, message_count=6):
    """构造一个带摘要的会话文件。"""
    path = Path(memory_module._get_session_path(session_id))
    data = {
        "session_id": session_id,
        "task_id": "task_a",
        "last_updated": "2026-08-31T10:00:00",
        "topic": "RAG",
        "conversation_summary": summary,
        "summarized_msg_count": cursor,
        "messages": [
            {"type": "human" if i % 2 == 0 else "ai", "data": {"content": f"msg-{i}"}}
            for i in range(message_count)
        ],
    }
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def _write_profile(learner_id: str, cards):
    profile_dir = Path(mm.PROFILE_DIR)
    profile_dir.mkdir(exist_ok=True)
    path = profile_dir / f"{learner_id}.json"
    path.write_text(
        json.dumps({"learner_id": learner_id, "updated_at": None, "cards": cards}, ensure_ascii=False),
        encoding="utf-8",
    )
    return path


def _write_note(rel_path: str):
    path = Path(mm.NOTES_DIR) / rel_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# note", encoding="utf-8")
    return path


def _write_vector_task(task_id: str, entries=2):
    task_dir = Path(mm.VECTOR_STORE_DIR) / task_id
    task_dir.mkdir(parents=True, exist_ok=True)
    metadata = {
        f"s1_{i}": {
            "session_id": "s1",
            "msg_idx": i,
            "topic": "RAG",
            "created_at": "2026-08-31T10:00:00",
            "user_msg": f"问题{i}",
            "assistant_msg": f"回答{i}",
            "content_hash": f"hash{i}",
        }
        for i in range(entries)
    }
    (task_dir / "metadata.json").write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
    return task_dir


# ============================================================
# 设置读写与热切换
# ============================================================

class TestMemorySettings:
    def test_default_enabled(self, memory_env):
        assert ms.load_memory_settings().enabled is True

    def test_save_and_hot_toggle(self, memory_env):
        """热切换：写盘后无需重启，下一次读取立即生效。"""
        assert ms.is_memory_enabled() is True
        saved = ms.save_memory_settings(False)
        assert saved.enabled is False
        assert ms.is_memory_enabled() is False

        ms.save_memory_settings(True)
        assert ms.is_memory_enabled() is True

    def test_corrupted_file_fails_to_paused(self, memory_env):
        ms.MEMORY_SETTINGS_PATH.write_text("{not json", encoding="utf-8")
        assert ms.is_memory_enabled() is False


# ============================================================
# 读取路径：build_context / manage_memory
# ============================================================

def _make_state(message_count=20):
    messages = []
    for i in range(message_count):
        messages.append(HumanMessage(content=f"用户问题{i}") if i % 2 == 0 else AIMessage(content=f"回答{i}"))
    messages.append(HumanMessage(content="最新问题"))
    return {
        "messages": messages,
        "conversation_summary": "这是一段旧摘要",
        "task_id": "task_a",
        "session_id": "s1",
    }


class TestBuildContext:
    def test_enabled_injects_summary(self, memory_env):
        ms.save_memory_settings(True)
        msgs = context_rag.build_context(_make_state(), "SYSTEM")
        system_contents = [m.content for m in msgs if isinstance(m, SystemMessage)]
        assert any("过往对话摘要" in c for c in system_contents)

    def test_disabled_skips_recall_but_keeps_summary(self, memory_env):
        """关闭后：无跨会话召回，但会话摘要（治理层）仍注入；
        窗口保留最近的完整问答和当前问题。"""
        ms.save_memory_settings(False)
        msgs = context_rag.build_context(_make_state(), "SYSTEM")
        assert len(msgs) == 2 + context_rag.DISPLAY_WINDOW + 1
        assert isinstance(msgs[2], HumanMessage)
        assert isinstance(msgs[-2], AIMessage)
        assert msgs[-1].content == "最新问题"

        system_contents = [m.content for m in msgs if isinstance(m, SystemMessage)]
        assert len(system_contents) == 2  # 系统提示词 + 摘要
        assert any("过往对话摘要" in c for c in system_contents)
        assert all("相关历史对话召回" not in c for c in system_contents)

    def test_manage_memory_runs_even_when_disabled(self, memory_env, monkeypatch):
        """关闭后摘要压缩仍执行（会话内治理豁免），但需 LLM 参与。"""
        ms.save_memory_settings(False)
        calls = []

        class _FakeLLM:
            def invoke(self, messages):
                return AIMessage(content="压缩后的摘要")

        monkeypatch.setattr(
            context_rag,
            "create_chat_model",
            lambda **kwargs: calls.append(kwargs) or _FakeLLM(),
        )
        state = _make_state(30)
        new_summary, new_cursor = context_rag.manage_memory(state)
        assert calls  # LLM 被调用（压缩未短路）
        assert new_summary == "压缩后的摘要"
        assert new_cursor == len(state["messages"]) - 1 - context_rag.KEEP_WINDOW
        assert isinstance(state["messages"][new_cursor - 1], AIMessage)
        assert isinstance(state["messages"][new_cursor], HumanMessage)


# ============================================================
# 写入路径：run_session_maintenance / save_session
# ============================================================

class TestWritePath:
    def test_maintenance_disabled_compression_kept_others_skipped(self, memory_env, monkeypatch):
        """关闭后维护精细化：摘要压缩保留（会话内治理），
        FAISS 索引与画像更新跳过（跨会话记忆）。"""
        ms.save_memory_settings(False)
        _write_session("s1", summary=None, cursor=0, message_count=24)

        class _FakeLLM:
            def invoke(self, messages):
                return AIMessage(content="压缩后的摘要")

        monkeypatch.setattr(context_rag, "create_chat_model", lambda **kwargs: _FakeLLM())

        assert memory_module.run_session_maintenance("s1") is True

        data = json.loads(Path(memory_module._get_session_path("s1")).read_text(encoding="utf-8"))
        assert data["conversation_summary"] == "压缩后的摘要"  # 摘要压缩执行
        assert data["summarized_msg_count"] == 24 - context_rag.KEEP_WINDOW
        assert data["messages"][data["summarized_msg_count"]]["type"] == "human"

        assert not (Path(mm.VECTOR_STORE_DIR) / "task_a").exists()  # FAISS 索引跳过
        profile_dir = Path(mm.PROFILE_DIR)
        assert not any(profile_dir.glob("*.json"))  # 画像更新跳过

    def test_index_session_for_rag_skipped_when_disabled(self, memory_env):
        ms.save_memory_settings(False)
        memory_module._index_session_for_rag(
            session_id="s1",
            task_id="task_a",
            messages=[{"role": "user", "content": "q"}, {"role": "assistant", "content": "a"}],
            topic="RAG",
        )
        assert not (Path(mm.VECTOR_STORE_DIR) / "task_a").exists()


# ============================================================
# 记忆项枚举与删除
# ============================================================

class TestMemoryItems:
    def test_list_and_delete_profile_card(self, memory_env):
        _write_profile("u1", [
            {"fact_type": "goal", "fields": {"subject": "RAG 检索"}, "ts": "2026-08-30T10:00:00"},
            {"fact_type": "preference", "fields": {"style": "直接讲解"}, "ts": "2026-08-30T11:00:00"},
        ])
        items = mm.list_memory_items("profile")
        assert len(items) == 2

        assert mm.delete_memory_item("profile", items[0]["id"]) is True
        remaining = mm.list_memory_items("profile")
        assert len(remaining) == 1
        assert remaining[0]["fact_type"] == "preference"

    def test_delete_summary_keeps_messages(self, memory_env):
        _write_session("s1")
        assert mm.delete_memory_item("summary", "s1") is True

        data = json.loads(Path(memory_module._get_session_path("s1")).read_text(encoding="utf-8"))
        assert data["conversation_summary"] is None
        assert data["summarized_msg_count"] == 0
        assert len(data["messages"]) == 6  # 原始消息保留

    def test_delete_note(self, memory_env):
        _write_note("daily/task_a/2026-08-30.md")
        assert mm.delete_memory_item("note", "daily/task_a/2026-08-30.md") is True
        assert not (Path(mm.NOTES_DIR) / "daily" / "task_a" / "2026-08-30.md").exists()

    def test_delete_note_rejects_path_traversal(self, memory_env):
        assert mm.delete_memory_item("note", "../../etc/passwd") is False

    def test_clear_all(self, memory_env):
        _write_profile("u1", [{"fact_type": "goal", "fields": {"subject": "x"}, "ts": "t"}])
        _write_session("s1")
        _write_session("s2")
        _write_note("task_a.md")
        _write_vector_task("task_a")
        # 注入进程缓存，验证清空时逐出
        vs._store_cache["task_a"] = object()

        cleared = mm.clear_all_memory()
        assert cleared == {
            "profile_cards": 1,
            "summaries": 2,
            "notes": 1,
            "vector_tasks": 1,
        }
        assert "task_a" not in vs._store_cache  # 缓存已逐出
        assert not (Path(mm.VECTOR_STORE_DIR) / "task_a").exists()
        assert mm.get_memory_stats()["profile_cards"] == 0

    def test_stats(self, memory_env):
        _write_profile("u1", [{"fact_type": "goal", "fields": {"subject": "x"}, "ts": "t"}])
        _write_session("s1")
        _write_note("task_a.md")
        _write_vector_task("task_a", entries=3)

        stats = mm.get_memory_stats()
        assert stats["profile_cards"] == 1
        assert stats["session_summaries"] == 1
        assert stats["notes"] == 1
        assert stats["vector_entries"] == 3
        assert stats["vector_tasks"] == 1


# ============================================================
# vector_store 助手
# ============================================================

class TestVectorStoreHelpers:
    def test_evict_store_removes_cache_and_files(self, memory_env):
        task_dir = _write_vector_task("task_a")
        vs._store_cache["task_a"] = object()

        assert vs.evict_store("task_a", remove_files=True) is True
        assert "task_a" not in vs._store_cache
        assert not task_dir.exists()


# ============================================================
# API 路由
# ============================================================

class TestMemoryAPI:
    def test_settings_roundtrip(self, api_client):
        response = api_client.get("/api/v1/memory/settings")
        assert response.status_code == 200
        payload = response.json()
        assert payload["enabled"] is True
        assert "stats" in payload

        response = api_client.put(
            "/api/v1/memory/settings",
            json={"enabled": False},
        )
        assert response.status_code == 200
        assert response.json()["enabled"] is False
        assert ms.is_memory_enabled() is False

    def test_items_list_and_delete(self, api_client):
        _write_session("s1")
        response = api_client.get("/api/v1/memory/items?type=summary")
        assert response.status_code == 200
        items = response.json()["items"]
        assert len(items) == 1
        assert items[0]["id"] == "s1"

        response = api_client.delete("/api/v1/memory/items/summary/s1")
        assert response.status_code == 200
        assert response.json()["deleted"] is True

        response = api_client.get("/api/v1/memory/items?type=summary")
        assert response.json()["items"] == []

    def test_items_invalid_type_rejected(self, api_client):
        response = api_client.get("/api/v1/memory/items?type=unknown")
        assert response.status_code == 422

    def test_delete_missing_item_404(self, api_client):
        response = api_client.delete("/api/v1/memory/items/summary/no-such-session")
        assert response.status_code == 404

    def test_clear_all(self, api_client):
        _write_profile("u1", [{"fact_type": "goal", "fields": {"subject": "x"}, "ts": "t"}])
        _write_session("s1")
        _write_note("task_a.md")
        _write_vector_task("task_a")

        response = api_client.post("/api/v1/memory/clear-all")
        assert response.status_code == 200
        cleared = response.json()["cleared"]
        assert cleared["profile_cards"] == 1
        assert cleared["summaries"] == 1
        assert cleared["notes"] == 1
        assert cleared["vector_tasks"] == 1
