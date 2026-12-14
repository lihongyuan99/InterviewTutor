"""离线验证记忆设置、真实对话图及跨目标边界，不访问用户数据。"""

import asyncio
import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage

from app.api import chat, notes, task_plan
from app.api.memory import router as memory_router
from app.core import (
    agent_builder as agent, context_rag, learning_profile, memory,
    memory_manager as manager, memory_settings, profile_store, vector_store,
)
from app.core.config import settings
from app.core.context_budget import input_budget, message_cost
from app.interview.progress import GoalProgressStore
from app.utils import file_io


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(memory_settings, "MEMORY_SETTINGS_PATH", tmp_path / "settings.json")
    monkeypatch.setattr(memory, "maybe_auto_title_task", lambda *_: None)
    monkeypatch.setattr(vector_store, "_store_cache", {})
    monkeypatch.setattr(profile_store, "PROFILE_STORE", "file")
    monkeypatch.setattr(settings, "RAG_ENABLED", True)
    monkeypatch.setattr(settings, "CHAT_BACKGROUND_MAINTENANCE", False)
    monkeypatch.setattr(vector_store, "rag_retrieve", lambda **_: "")
    monkeypatch.setattr(vector_store, "index_session", lambda **_: True)
    memory.upsert_task("task_a", "面试", "★", kind="interview_goal", target_role="Agent 应用工程师")


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(chat.router)
    app.include_router(memory_router, prefix="/memory")
    app.include_router(notes.router, prefix="/notes")
    app.include_router(task_plan.router)
    with TestClient(app) as api:
        yield api


def turn(text, session="s", task="task_a", **flags):
    state = memory.load_session(session) or {"session_id": session, "task_id": task, "messages": []}
    state["messages"].extend([HumanMessage(content=text), AIMessage(content="举例：缓存不会自动失效")])
    memory.save_session({**state, **flags}, index_for_rag=False)


@pytest.mark.parametrize("bulk", [False, True])
def test_deleted_note_does_not_reappear_in_plan_or_stale_confirmation(client, bulk):
    secret = "应该被移除的旧笔记"
    previous = {"task_id": "task_a", "plan": ["学习"], "userNotes": secret, "content": secret}
    memory.save_task_note("task_a", secret)
    file_io.save_json({
        **previous, "draft_plan": previous, "_plan_session": {"draft_plan": previous},
    }, memory._get_task_plan_path("task_a"))
    if bulk:
        client.post("/memory/clear-category", json={"type": "note"}).raise_for_status()
    else:
        client.delete("/memory/items/note/task/task_a.md").raise_for_status()
    saved = client.get("/notes/task?task_id=task_a").json()
    assert saved["userNotes"] == saved["content"] == ""
    assert saved["plan"] == ["学习"]
    assert secret not in Path(memory._get_task_plan_path("task_a")).read_text()
    client.post("/task-plan/confirm", json={"task_id": "task_a", "plan": previous}).raise_for_status()
    assert not memory.get_task_note("task_a")["content"]
    assert not Path(memory._get_task_note_path("task_a")).exists()


def test_existing_json_only_note_remains_discoverable_until_deleted(client):
    path = memory._get_task_plan_path("task_a")
    file_io.save_json({"plan": ["学习"], "userNotes": "旧格式"}, path)
    memory.save_task_plan("task_a", {"plan": ["保留步骤"]})
    assert memory.get_task_note("task_a")["content"] == "旧格式"
    assert manager.list_memory_items("note")[0]["id"] == "task/task_a.md"
    client.post("/memory/clear-all").raise_for_status()
    assert memory.get_task_note("task_a")["plan"] == ["保留步骤"]
    assert memory.get_task_note("task_a")["content"] == ""


def test_clearing_before_background_job_prevents_late_import(client, monkeypatch):
    batches = []
    monkeypatch.setattr(vector_store, "index_session", lambda **kw: batches.append(kw) or True)
    turn("我不会历史内容")
    client.post("/memory/clear-all").raise_for_status()
    turn("我不会最新内容")
    assert memory.run_session_maintenance("s")
    assert [(b["start_index"], len(b["messages"])) for b in batches] == [(2, 2)]
    assert [c["fields"]["topic"] for c in profile_store.load_profile("local_user")["cards"]] == ["最新内容"]


def test_single_goal_clear_does_not_discard_another_goal(client, monkeypatch):
    batches = []
    monkeypatch.setattr(vector_store, "index_session", lambda **kw: batches.append(kw) or True)
    turn("一")
    turn("二", session="other", task="task_b")
    (Path(vector_store.VECTOR_STORE_DIR) / "task_a").mkdir(parents=True)
    client.delete("/memory/items/vector/task_a").raise_for_status()
    assert memory.run_session_maintenance("s") and memory.run_session_maintenance("other")
    assert [b["task_id"] for b in batches] == ["task_b"]


def test_clearing_summary_rejects_late_result_and_starts_after_old_messages(client, monkeypatch):
    turn("旧内容", conversation_summary="旧摘要")
    raw = file_io.load_json(memory._get_session_path("s"))
    client.delete("/memory/items/summary/s").raise_for_status()
    assert not memory._commit_session_summary(
        "s", expected_cursor=0, expected_prefix_digest=memory._message_prefix_digest(raw["messages"], 2),
        new_cursor=2, new_summary="清除前的迟到摘要",
    )
    turn("新内容")
    cursors = []
    def record_cursor(state):
        cursors.append(state["summarized_msg_count"])
        return "", state["summarized_msg_count"]

    monkeypatch.setattr(context_rag, "manage_memory", record_cursor)
    assert memory.run_session_maintenance("s")
    assert cursors == [2]
    assert len(memory.load_session("s")["messages"]) == 4


@pytest.mark.parametrize("url", ["/task-plan/from-chat", "/task-plan/propose"])
def test_plan_cannot_borrow_another_goals_session(client, monkeypatch, url):
    turn("其他目标", session="other", task="task_b")
    monkeypatch.setattr(task_plan, "generate_task_plan_from_state", lambda *_: {"plan": ["不该执行"]})
    result = client.post(url, json={"task_id": "task_a", "session_id": "other", "source": "chat"})
    assert result.status_code == 409
    assert not memory.get_task_plan_data("task_a")


def test_user_corrections_and_goals_are_scoped():
    turn("我不会缓存")
    turn("我已经掌握了缓存")
    turn("我不会数据库", session="other", task="task_b")
    assert memory.run_session_maintenance("s") and memory.run_session_maintenance("other")
    context = agent._inject_profile("提示", {"task_id": "task_a"})
    assert "缓存" in context and "mastered" in context
    assert "weak" not in context and "数据库" not in context and "自动失效" not in context
    assert not learning_profile.extract_learning_facts("你觉得我不会缓存吗？", "我不会数据库", "s")


def test_disabled_turn_stays_private_after_reenable(monkeypatch):
    batches = []
    monkeypatch.setattr(vector_store, "index_session", lambda **kw: batches.append(kw) or True)
    monkeypatch.setattr(vector_store, "rag_retrieve", lambda **_: "旧会话")
    memory_settings.save_memory_settings(False)
    turn("我不会禁用期间的内容")
    memory_settings.save_memory_settings(True)
    state = {"task_id": "task_a", "_allow_memory": False, "messages": [HumanMessage(content="问题")]}
    assert not context_rag.prepare_recall(state)
    turn("我不会上轮已禁止的内容", _allow_memory=False)
    turn("我不会公开内容")
    assert memory.run_session_maintenance("s")
    assert [b["start_index"] for b in batches] == [4]
    assert [c["fields"]["topic"] for c in profile_store.load_profile("local_user")["cards"]] == ["公开内容"]


def test_first_message_recall_and_long_turn_budget(monkeypatch):
    calls = []
    monkeypatch.setattr(vector_store, "rag_retrieve", lambda **kw: calls.append(kw) or "昨天的问答")
    state = {"task_id": "task_a", "session_id": "fresh", "messages": [HumanMessage(content="昨天讲到哪了？")]}
    first = context_rag.build_context(state, "系统指令")
    assert "昨天的问答" in str(first) and calls[0]["exclude_session"] == "fresh"
    state["messages"] = [HumanMessage(content="旧" * 17000), AIMessage(content="答" * 17000),
                         HumanMessage(content="开头" + "内容" * 5000 + "结尾")]
    inputs = context_rag.build_context(state, "系统指令")
    assert sum(map(message_cost, inputs)) <= input_budget()
    assert inputs[-1].content.startswith("开头") and inputs[-1].content.endswith("结尾")
    assert len(state["messages"][0].content) == 17000


def test_real_stream_saves_once_when_maintenance_fails(client, monkeypatch):
    calls = []

    class FakeTutor:
        async def astream(self, inputs, config=None):
            calls.append(inputs)
            yield AIMessageChunk(content="流式回答")

    def broken(*args, **kwargs):
        raise RuntimeError("模拟后台失败")

    monkeypatch.setattr(agent, "create_chat_model", lambda **_: FakeTutor())
    monkeypatch.setattr(memory, "run_session_maintenance", broken)
    result = client.post("/chat/stream", json={"task_id": "task_a", "session_id": "s", "message": "什么是 RAG？"})
    result.raise_for_status()
    events = [json.loads(line) for line in result.iter_lines()]
    assert events[-1]["event"] == "done"
    assert "".join(e["data"]["text"] for e in events if e["event"] == "delta") == "流式回答"
    assert len(calls) == 1 and len(memory.load_session("s")["messages"]) == 2
    assert client.post("/chat/stream", json={"task_id": "task_b", "session_id": "s", "message": "其他问题"}).status_code == 409
    assert len(calls) == 1


def test_tutor_uses_recent_gap_not_best_score_or_other_goals():
    own = GoalProgressStore("local_user", "task_a")
    own.record_attempt("q", 5, {}, [])
    own.record_attempt("q", 1, {}, ["缺少量化依据"])
    GoalProgressStore("local_user", "task_b").record_attempt("q", 2, {}, ["其他目标内容"])
    state = {"messages": [HumanMessage(content="今天应该复习什么？")], "task_id": "task_a"}
    background = context_rag.training_context(state)
    assert "缺少量化依据" in background and "Agent 应用工程师" in background
    assert "其他目标内容" not in background
    assert not context_rag.training_context({**state, "messages": [HumanMessage(content="什么是缓存？")]})
    memory_settings.save_memory_settings(False)
    assert not context_rag.training_context(state)


@pytest.mark.parametrize("recall", ["", "历史证据"])
def test_parallel_workers_share_recall_and_misses(monkeypatch, recall):
    calls = []
    observed = []
    monkeypatch.setattr(vector_store, "rag_retrieve", lambda **kw: calls.append(kw) or recall)

    async def worker(state):
        observed.append(str(context_rag.build_context(state, "提示")))
        return {}

    for name in ("tutor_node", "judge_node", "inquiry_node"):
        monkeypatch.setattr(agent, name, worker)
    plan = agent.ExecutionPlan(
        needs_tutor_answer=True, needs_judge=True, needs_inquiry=True,
        request_plan=False, request_summary=False, is_concluding=False,
    )
    state = {"task_id": "task_a", "session_id": "s", "plan": plan, "messages": [HumanMessage(content="问题")]}
    asyncio.run(agent.parallel_workers_node(state))
    assert len(calls) == 1 and len(observed) == 3
    assert all(("历史证据" in text) == bool(recall) for text in observed)
    assert "_prepared_recall" not in state


def test_summary_and_recent_turns_do_not_overlap():
    history = [HumanMessage(content="已总结旧问题"), AIMessage(content="已总结旧回答"),
               HumanMessage(content="新问题"), AIMessage(content="新回答"), HumanMessage(content="继续")]
    state = {"messages": history, "conversation_summary": "压缩后的旧内容", "summarized_msg_count": 2}
    inputs = context_rag.build_context(state, "提示")
    assert "已总结旧问题" not in str(inputs) and "已总结旧回答" not in str(inputs)
    assert "压缩后的旧内容" in str(inputs)
    assert [m.content for m in inputs[-3:]] == ["新问题", "新回答", "继续"]


def test_maintenance_skips_unmarked_legacy_turns(monkeypatch):
    batches = []
    monkeypatch.setattr(vector_store, "index_session", lambda **kw: batches.append(kw) or True)
    turn("我不会旧知识")
    path = memory._get_session_path("s")
    data = file_io.load_json(path)
    for key in ("profile_cursor", "vector_cursor"):
        data.pop(key)
    file_io.save_json(data, path)
    assert memory.run_session_maintenance("s")
    assert not batches and not profile_store.load_profile("local_user")["cards"]
    turn("我不会新知识")
    assert memory.run_session_maintenance("s")
    assert [b["start_index"] for b in batches] == [2]
    assert [c["fields"]["topic"] for c in profile_store.load_profile("local_user")["cards"]] == ["新知识"]


@pytest.mark.parametrize("url", ["/task-plan/from-chat", "/task-plan/propose"])
def test_plan_from_history_includes_summary_without_repeating_old_turns(client, monkeypatch, url):
    turn("已被摘要的原文", conversation_summary="旧摘要", summarized_msg_count=2)
    turn("最近问题")
    captured = []

    def record(state, *_):
        captured.extend(context_rag.build_context(state, "计划"))
        return {"plan": ["第 1 天学习"]}

    monkeypatch.setattr(task_plan, "generate_task_plan_from_state", record)
    client.post(url, json={"task_id": "task_a", "session_id": "s", "source": "chat"}).raise_for_status()
    assert "最近问题" in str(captured) and "旧摘要" in str(captured)
    assert "已被摘要的原文" not in str(captured)


def test_plan_dialog_respects_current_chat_memory_switch(monkeypatch):
    from app.core.task_plan import generator, dialog

    captured = []
    monkeypatch.setattr(generator, "_get_chat_model", lambda: None)
    monkeypatch.setattr(dialog, "_has_enough_info", lambda *_: True)
    monkeypatch.setattr(generator, "generate_task_plan_from_state",
                        lambda state, *_: captured.append(state) or {"plan": ["第 1 天学习"]})
    memory.save_task_plan("task_a", {agent.PLAN_SESSION_KEY: {"status": "collecting", "mode": "init"}})
    query = "准备两周的 RAG 面试，每天一小时"
    result = asyncio.run(agent.plan_node({
        "task_id": "task_a", "session_id": "s", "_allow_memory": False,
        "messages": [HumanMessage(content=query)],
    }))
    assert result["plan_handled"] and len(captured) == 1
    assert captured[0]["session_id"] == "s" and captured[0]["_allow_memory"] is False
    assert [m.content for m in captured[0]["messages"]] == [query]
