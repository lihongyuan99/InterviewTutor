"""Fictional goal and provider integration. No production records or remote calls."""
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, SystemMessage, ToolMessage, messages_to_dict

from app.api import chat, session_forks as api
from app.core import memory, session_forks as forks
from app.core.context_budget import ContextLimits
from app.core.search_provenance import SAVED_SEARCH_PROVENANCE
from app.utils import file_io


@pytest.fixture
def stage(monkeypatch, tmp_path):
    goal, other = "goal_fake_a", "goal_fake_b"
    sess = "goal_fake_a__20260101__010203"
    monkeypatch.setattr(memory, "MEMORY_DIR", str(tmp_path / "sessions"))
    monkeypatch.setattr(memory, "get_task", lambda key: {"id": key} if key in (goal, other) else None)
    def reject(*args, **kwargs): pytest.fail("main write or tool")
    for name in ("save_task_plan", "run_session_maintenance", "save_session"):
        monkeypatch.setattr(memory, name, reject)
    monkeypatch.setattr(chat, "_invoke_agent", reject)
    log, searches, selections = [], [], []
    failure = [False]
    async def search(params):
        searches.append(params["query"])
        return [SimpleNamespace(title="SQLite", url="https://sqlite.org/fts5.html", snippet="public fixture")]
    class Model:
        async def astream(self, inputs, config=None):
            log.append([(m.type, m.content) for m in inputs])
            yield AIMessageChunk(content="合成")
            if failure[0]: raise RuntimeError("PRIVATE_PROVIDER_ERROR")
            yield AIMessageChunk(content="回答")
    async def validate(opts):
        selections.append(opts)
    monkeypatch.setattr(api, "create_chat_model", lambda **kw: Model())
    monkeypatch.setattr(api, "search_tool", SimpleNamespace(ainvoke=search))
    monkeypatch.setattr(api, "validate_tutor_options", validate)
    monkeypatch.setattr(api, "context_limits", lambda *args, **kwargs: ContextLimits(1300, 1000, 170, 130, "workbuddy/test", "high"))
    report = {"provider": "magpie", "status": "found", "source_count": 1,
              "sources": [{"title": "SQLite", "url": "https://sqlite.org/fts5.html"}]}
    rows = [SystemMessage(content="HIDDEN_SYSTEM"),
            HumanMessage(content="保留的第一问"), AIMessage(content="保留第一答"),
            ToolMessage(content="HIDDEN_TOOL", tool_call_id="fixture"),
            HumanMessage(content="重试原问题"),
            AIMessage(content="第二个答案\n\nMagpie 网页来源：\n- [公开资料](https://sqlite.org/fts5.html)",
                      additional_kwargs={SAVED_SEARCH_PROVENANCE: report}),
            HumanMessage(content="REMOVED_SUFFIX"), AIMessage(content="同样不可用的后缀")]
    data = {"task_id": goal, "session_id": sess, "conversation_summary": "HIDDEN_PARENT_SUMMARY",
            "vector_cursor": 1, "profile_cursor": 1, "messages": messages_to_dict(rows)}
    path = Path(memory._get_session_path(sess))
    file_io.save_json(data, str(path))
    assets = {}
    for name in ("resume.txt", "manual_note.md", "plan.json", "report.json", "rating.json", "global.json", "vectors.json"):
        asset = tmp_path / name
        asset.write_text(f"PRIVATE_ASSET {name}")
        assets[asset] = asset.read_bytes()
    app = FastAPI()
    app.include_router(api.router)
    app.include_router(chat.router)
    return SimpleNamespace(client=TestClient(app, base_url="http://127.0.0.1:8000"),
        goal=goal, other=other, sess=sess, base=f"/history/tasks/{goal}/branches", source=path, data=data,
        assets=assets, log=log, failure=failure, searches=searches, selections=selections)


def create(stage, mode, window=None):
    target = stage.sess + ("-5" if mode == "retry" else "-4")
    params = {"source_id":stage.sess, "anchor_id":target, "mode":mode, "window_turns":window}
    response = stage.client.post(stage.base + "/preview", json=params)
    assert response.status_code == 200, response.text
    preview = response.json()
    body = {**params, "revision":preview["revision"], "operation_id":str(uuid4())}
    if mode == "edit": body["draft"] = "编辑之后"
    result = stage.client.post(stage.base, json=body)
    assert result.status_code == 200, result.text
    return result.json(), preview, body


def send(stage, branch, message, search=False, op=None, options=None):
    op = op or str(uuid4())
    response = stage.client.post("/chat/branches/" + branch["branch_id"] + "/stream", json={
        "task_id":stage.goal, "revision":branch["revision"], "message":message, "operation_id":op,
        "search_public":search, "tutor_options":options,
    })
    assert response.status_code == 200, response.text
    return [json.loads(row) for row in response.text.splitlines()], op


def get(stage, branch):
    return stage.client.get(stage.base + "/" + branch["branch_id"]).json()


def test_edit_preview_then_send_without_main_history_and_retry_replay(stage):
    original = stage.source.read_bytes()
    branch, preview, body = create(stage, "edit")
    assert [r["content"] for r in preview["rows"]] == ["保留的第一问", "保留第一答"]
    assert branch["draft"] == "编辑之后" and stage.log == []
    assert stage.client.post(stage.base, json=body).json() == branch
    opts = {"revision":"3" * 32, "model_id":"workbuddy/test", "effort":"high", "context_window":65536}
    events, op = send(stage, branch, branch["draft"], options=opts)
    assert [e["event"] for e in events] == ["start", "delta", "delta", "done"]
    assert events[-1]["data"]["context_usage"]["history"] > 0
    assert stage.selections[0].model_dump() == opts
    assert "第一问" in str(stage.log) and "编辑之后" in str(stage.log)
    assert all(token not in str(stage.log) for token in ("HIDDEN", "REMOVED_SUFFIX", "第二个答案", "PRIVATE_ASSET"))
    replay, _ = send(stage, branch, branch["draft"], options=opts, op=op)
    assert replay[-1] == events[-1] and len(stage.log) == 1
    assert [r["content"] for r in get(stage, branch)["messages"]][-2:] == ["编辑之后", "合成回答"]
    normal = stage.client.post("/chat/stream", json={"task_id":stage.goal, "session_id":branch["branch_id"], "message":"帮我写计划"})
    assert normal.status_code == 409
    assert stage.source.read_bytes() == original
    assert all(path.read_bytes() == value for path, value in stage.assets.items())
    assert [s["session_id"] for s in memory.list_task_sessions(stage.goal)] == [stage.sess]


def test_rebuild_window_fences_stale_and_other_goal_and_strips_search_artifacts(stage):
    branch, preview, body = create(stage, "rebuild", 1)
    assert [r["content"] for r in preview["rows"]] == ["重试原问题", "第二个答案"]
    assert (preview["earlier_omitted_turns"], preview["later_omitted_turns"]) == (1, 1)
    assert "sqlite.org" not in str(preview) and branch["draft"] == "" and not stage.log
    stage.data["messages"] += messages_to_dict([HumanMessage(content="新增"), AIMessage(content="新增答复")])
    file_io.save_json(stage.data, str(stage.source))
    assert stage.client.post(stage.base, json={**body,"operation_id":str(uuid4())}).status_code == 409
    assert stage.client.post(stage.base, json=body).status_code == 200
    other = stage.base.replace(stage.goal, stage.other)
    assert stage.client.get(other + "/" + branch["branch_id"]).status_code == 404
    assert stage.client.post(other, json={**body,"operation_id":str(uuid4())}).status_code == 404
    assert stage.client.get(stage.base, headers={"Origin":"https://outside.example.org"}).status_code == 403


def test_retry_exact_search_denied_failure_not_saved_and_archive_revision(stage):
    branch, _, _ = create(stage, "retry")
    assert branch["draft"] == "重试原问题"
    assert send(stage, branch, "不是原问题")[0][-1]["data"]["status"] == 422
    assert send(stage, branch, branch["draft"], search=True)[0][-1]["data"]["status"] == 422
    assert not stage.log and not stage.searches
    stage.failure[0] = True
    events, _ = send(stage, branch, branch["draft"])
    assert events[-1]["event"] == "error" and "PRIVATE_PROVIDER_ERROR" not in str(events)
    assert get(stage, branch) == branch
    assert stage.log[0][-1] == ("human", "重试原问题")
    stage.failure[0] = False
    assert send(stage, branch, branch["draft"])[0][-1]["event"] == "done"
    final = get(stage, branch)
    url = stage.base + "/" + branch["branch_id"]
    archived = stage.client.patch(url, json={"archived":True,"revision":final["revision"]}).json()
    assert archived["archived"] and archived["messages"] == final["messages"]
    assert send(stage, archived, "归档禁发")[0][-1]["data"]["status"] == 409
    restored = stage.client.patch(url, json={"archived":False,"revision":archived["revision"]}).json()
    assert restored["revision"] != final["revision"] and not restored["archived"]
    assert send(stage, final, "旧版本禁发")[0][-1]["data"]["status"] == 409
    assert len(stage.log) == 2


def test_explicit_search_only_queries_standalone_new_text(stage):
    branch, _, _ = create(stage, "rebuild", 1)
    phrase = "联网搜索：SQLite FTS5 官网文档"
    assert send(stage, branch, "缺少明确的限定", search=True)[0][-1]["data"]["status"] == 422
    assert send(stage, branch, phrase)[0][-1]["event"] == "done"
    assert stage.searches == []
    events, _ = send(stage, get(stage, branch), phrase, search=True)
    assert stage.searches == ["SQLite FTS5 官网文档"]
    assert events[-1]["data"]["web_search"]["source_count"] == 1
    assert "重试原问题" not in str(stage.log[-1]) and "public fixture" in str(stage.log[-1])


def test_no_concurrent_spend_locked_branch_and_branch_only_extract(stage):
    branch, _, _ = create(stage, "edit")
    with forks.locked(forks._path(stage.goal, branch["branch_id"])):
        assert send(stage, branch, "忙碌时不要再调用")[0][-1]["data"]["status"] == 409
    assert not stage.log
    rows = [{"role":role, "content":f"只来自分支 {n} " + "x" * 140} for n in range(20) for role in ("user","assistant")]
    inputs = forks.branch_inputs(rows, "当轮问题", budget=560)
    assert inputs[-1].content == "当轮问题" and len(inputs) < len(rows)
    assert any("本分支更早" in m.content for m in inputs)
    with pytest.raises(forks.ForkError, match="完整问题"):
        forks.branch_inputs(rows, "太长" * 1000, budget=560)
