"""All records used here are synthetic, with every write scoped to tmp_path."""
from pathlib import Path
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage

from app.api import memory as memory_api
from app.core import memory as store
from app.core import memory_manager as manager
from app.core import memory_settings, profile_store, vector_store
from app.core.context_rag import build_context


def test_goal_forget_keeps_sources_and_fences_pending_preclear_turns(tmp_path, monkeypatch):
    for mod, attr, name in [
        (store, "MEMORY_DIR", "sessions"), (manager, "SESSIONS_DIR", "sessions"),
        (store, "NOTES_DIR", "notes"), (manager, "NOTES_DIR", "notes"),
        (profile_store, "PROFILE_DIR", "profiles"), (manager, "PROFILE_DIR", "profiles"),
        (vector_store, "VECTOR_STORE_DIR", "vectors"), (manager, "VECTOR_STORE_DIR", "vectors"),
    ]:
        monkeypatch.setattr(mod, attr, str(tmp_path / name))
        (tmp_path / name).mkdir(exist_ok=True)
    monkeypatch.setattr(memory_settings, "MEMORY_SETTINGS_PATH", tmp_path / "settings.json")
    monkeypatch.setattr(profile_store, "PROFILE_STORE", "file")
    monkeypatch.setattr(store, "get_task", lambda key: {"id": key, "kind": "interview_goal"} if key in ("goal_a", "goal_b") else None)
    notes = store.save_task_note("goal_a", "手写的测试笔记")
    files = {}
    for name in ("resume.pdf", "job.md", "report.json"):
        files[name] = tmp_path / name
        files[name].write_text(f"synthetic {name}")
    for task in ("goal_a", "goal_b"):
        store.save_session({"session_id": task + "_session", "task_id": task, "messages": [
            HumanMessage(content="我不懂排队论"), AIMessage(content="回答"),
        ], "conversation_summary": "会话内摘要"}, index_for_rag=False)
        cache = tmp_path / "vectors" / task
        cache.mkdir()
        (cache / "metadata.json").write_text("{}")
    store_path = Path(store._get_session_path("goal_a_session"))
    pending = json.loads(store_path.read_text())
    pending.update(profile_cursor=0, vector_cursor=0)
    store_path.write_text(json.dumps(pending))

    def card(task, fact, fields, day):
        return {"task_id": task, "fact_type": fact, "fields": fields, "ts": f"2026-09-{day:02}"}

    profile = {"learner_id": "local_user", "cards": [
        card("goal_a", "skill_state", {"topic": "**模型过拟合", "level": "weak"}, 1),
        card("goal_a", "skill_state", {"topic": "模型过拟合**", "level": "mastered"}, 2),
        card("goal_b", "skill_state", {"topic": "独立岗位", "level": "weak"}, 3),
        card(None, "skill_state", {"topic": "旧版画像", "level": "weak"}, 4),
        card(None, "preference", {"style": "用中文回答"}, 5),
    ]}
    profile_store.save_profile(profile)
    app = FastAPI()
    app.include_router(memory_api.router, prefix="/memory")
    client = TestClient(app)

    rows = client.get("/memory/personalization?task_id=goal_a").json()["items"]
    assert [i["scope"] for i in rows] == ["shared", "legacy", "goal"]
    one = rows[-1]
    assert (one["text"], one["label"]) == ("模型过拟合", "已掌握")
    assert len(profile_store.load_profile("local_user")["cards"]) == 5
    assert client.delete(f"/memory/personalization/items/{one['id']}?task_id=goal_b").status_code == 404
    assert client.delete(f"/memory/personalization/items/{one['id']}?task_id=goal_a").status_code == 200
    remaining = profile_store.load_profile("local_user")["cards"]
    assert len(remaining) == 3
    profile["cards"] = [*remaining, card("goal_a", "goal", {"subject": "会话安全"}, 6)]
    profile_store.save_profile(profile)

    assert client.put("/memory/personalization", json={"enabled": False}).json() == {"enabled": False}
    assert not memory_settings.is_memory_enabled()
    result = client.delete("/memory/personalization/goals/goal_a")
    assert result.status_code == 200, result.text
    assert result.json() == {"profile_cards": 1, "cross_chat_index": True}
    assert client.delete("/memory/personalization/goals/nonexistent").status_code == 404
    assert not (tmp_path / "vectors/goal_a").exists()
    assert (tmp_path / "vectors/goal_b").exists()
    assert store.get_task_note("goal_a")["content"] == notes["content"]
    assert all(file.read_text() == f"synthetic {name}" for name, file in files.items())
    raw = json.loads(store_path.read_text())
    assert raw["messages"] == pending["messages"]
    assert raw["conversation_summary"] == pending["conversation_summary"]
    assert raw["profile_cursor"] == raw["vector_cursor"] == len(raw["messages"])

    client.put("/memory/personalization", json={"enabled": True})
    assert store.run_session_maintenance("goal_a_session")
    assert profile_store.load_profile("local_user")["cards"] == remaining
    assert not (tmp_path / "vectors/goal_a").exists()
