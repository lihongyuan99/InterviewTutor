"""JD prep runtime regressions: only generated text and a tiny exact question bank."""

import asyncio
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.api.jd_preparation import router
from app.core import memory
from app.core.task_plan import local_append
from app.knowledge.snapshot import KnowledgeSnapshot, snapshot_manager
from app.prep import jd_advice, jd_runs, jd_tools, store


def make_client():
    app = FastAPI()
    app.include_router(router)
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "local-prep.sqlite")
    monkeypatch.setattr(memory, "NOTES_DIR", str(tmp_path / "notes"))
    monkeypatch.setattr(memory, "get_task", lambda key: {"kind": "interview_goal"} if key in {"goal", "other"} else None)
    db_path = tmp_path / "bank.sqlite"
    with sqlite3.connect(db_path) as db:
        db.execute("CREATE TABLE knowledge (id TEXT, question TEXT, dimension TEXT, tags TEXT, source_file TEXT)")
        db.executemany("INSERT INTO knowledge VALUES (?,?,?,?,?)", [
            ("fts5", "SQLite 全文检索有哪些取舍？", "storage", "SQLite", "storage/fts.md"),
            ("redis-cache", "Redis 缓存击穿如何处理？", "storage", "Redis", "storage/redis.md"),
            ("unrelated", "Java 锁的可重入性是什么？", "java", "Java", "java/locks.md"),
        ])
    snap = KnowledgeSnapshot("published-fixture01", db_path, tmp_path, {"release_id": "published-fixture01"})
    seen = []
    monkeypatch.setattr(snapshot_manager, "resolve", lambda key=None: seen.append(key) or snap)
    resume = store.add_material("goal", "resume", "候选人合成简历", "text", [
        {"location": "第 1 页", "text": "其他材料只供本机使用。"},
        {"location": "项目经历", "text": "独立实现 SQLite 检索，负责关键模块。\n不要把横线下的材料曝光。"},
    ])["id"]
    jd = store.add_material("goal", "jd", "合成岗位 JD", "paste", [
        {"location": "岗位要求", "text": "需要有 SQLite 检索经验。\n熟悉 Redis 缓存。\n邮箱：nobody@example.invalid"},
    ])["id"]
    another = store.add_material("other", "resume", "其他目标不可见", "text",
                                  [{"location": "其他", "text": "其他 SQLite 证据"}])["id"]
    return make_client(), {"resume_id": resume, "jd_id": jd, "operation_id": str(uuid4())}, another, db_path, seen


ROOT = "/goals/goal/prep/jd-runs"


def started(client, inputs):
    res = client.post(ROOT, json=inputs)
    assert res.status_code == 201, res.text
    return res.json()


def advance(client, run, phase=None):
    res = client.post(f"{ROOT}/{run['id']}/steps/{phase or run['next_step']}", json={"revision": run["revision"]})
    assert res.status_code == 200, res.text
    return res.json()


def draft(client, inputs):
    run = started(client, inputs)
    for _ in range(3):
        run = advance(client, run)
    assert run["status"] == "draft"
    return run


def approve(client, run, *, approval=None, consent=True):
    return client.post(f"{ROOT}/{run['id']}/confirm", json={
        "approval": approval if approval is not None else run["draft"]["approval"], "consent": consent,
    })


def test_checkpoint_resume_exact_citations_and_frozen_original_questions(env):
    client, inputs, another, _, snapshots = env
    assert client.post(ROOT, json={k: v for k, v in inputs.items() if k != "jd_id"}).status_code == 422
    assert client.post(ROOT, json={**inputs, "resume_id": another}).status_code == 409
    start = started(client, inputs)
    assert start["version"] == 1 and start["next_step"] == "evidence" and start["revision"] == 0
    assert started(client, inputs)["id"] == start["id"]
    assert client.post(ROOT, json={**inputs, "jd_id": inputs["resume_id"]}).status_code == 409
    assert client.post(f"{ROOT}/{start['id']}/steps/questions", json={"revision": 0}).status_code == 409

    evidence = advance(client, start)
    assert evidence["next_step"] == "questions"
    assert evidence["evidence"][1]["evidence"] is None
    assert "nobody@example.invalid" not in str(evidence["evidence"])
    assert advance(client, start, "evidence")["revision"] == 1

    # Fresh application instance, same durable DB. No in-memory job needed.
    client = make_client()
    recovered = client.get(f"{ROOT}/{start['id']}").raise_for_status().json()
    assert recovered["id"] == start["id"] and recovered["next_step"] == "questions"
    result = client.get(f"{ROOT}/{start['id']}/citations/R1").raise_for_status().json()
    assert result["text"] == "独立实现 SQLite 检索，负责关键模块。"
    assert result["location"] == "项目经历"
    assert "不要把横线" not in result["text"]
    assert client.get(f"{ROOT}/{start['id']}/citations/R2").status_code == 404
    assert client.get(f"/goals/other/prep/jd-runs/{start['id']}/citations/R1").status_code == 404

    original = advance(client, recovered)
    questions = original["questions"]
    assert questions["requested"] == 3 and len(questions["items"]) == 2 and questions["explanation"]
    assert {q["question_id"] for q in questions["items"]} == {"fts5", "redis-cache"}
    assert all("snapshot_id=published-fixture01" in row["href"] for row in questions["items"])
    assert snapshots[0] is None and all(snapshot == "published-fixture01" for snapshot in snapshots[1:])
    second = started(client, {**inputs, "operation_id": str(uuid4())})
    assert second["id"] != start["id"] and second["version"] == 2 and second["next_step"] == "evidence"
    assert client.get(ROOT, headers={"Origin":"https://foreign.invalid"}).status_code == 403


def test_apply_once_preserves_existing_plan_draft_progress_and_notes(env):
    client, inputs, *_ = env
    memory.save_task_note("goal", "这些人类笔记不能更改")
    memory.save_task_plan("goal", {"plan": ["原步骤"], "draft_plan": {"plan": ["另一个草案"]},
                                   "planChecklist": {"0": False, "10": True}, "progress": 50})
    run = draft(client, inputs)
    steps = [item["text"] for item in run["draft"]["additions"]]
    assert steps and memory.get_task_plan_data("goal")["plan"] == ["原步骤"]
    assert approve(client, run, consent=False).status_code == 422
    assert approve(client, run, approval="a"*64).status_code == 409
    # Checklist changes during review are preserved and don't invalidate the actual plan diff.
    memory.save_task_plan("goal", {"planChecklist": {"0": True, "10": True}})
    with ThreadPoolExecutor(4) as workers:
        results = list(workers.map(lambda _: approve(make_client(), run), range(4)))
    assert all(res.status_code == 200 for res in results), [(res.status_code,res.text) for res in results]
    assert all(res.json()["receipt"]["added"] == len(steps) for res in results)
    latest = memory.get_task_note("goal")
    assert latest["plan"] == ["原步骤", *steps]
    assert latest["planChecklist"] == {"0": True, "10": True}
    assert latest["content"] == "这些人类笔记不能更改"
    assert latest["draft_plan"] == {"plan": ["另一个草案"]} and latest["progress"] == 50
    assert memory.JD_PLAN_RECEIPTS_KEY not in latest
    assert results[0].json()["status"] == "confirmed"


def test_plan_saved_before_checkpoint_crash_restarts_without_duplicate_or_stale_material(env, monkeypatch):
    client, inputs, *_ = env
    memory.save_task_plan("goal", {"plan":["原步骤"]})
    proposed = draft(client, inputs)
    add = [item["text"] for item in proposed["draft"]["additions"]]
    real_record = jd_runs._record
    crash = []

    def fail_final(db, run, phase, result, *args):
        if phase == "confirmed" and not crash:
            crash.append(True)
            raise RuntimeError("synthetic crash after atomic plan write, before SQLite checkpoint")
        return real_record(db, run, phase, result, *args)

    monkeypatch.setattr(jd_runs, "_record", fail_final)
    assert approve(client, proposed).status_code == 500
    assert memory.get_task_plan_data("goal")["plan"] == ["原步骤", *add]
    with sqlite3.connect(store.DB_PATH) as db:
        assert db.execute("SELECT COUNT(*) FROM jd_prep_steps WHERE step='confirmed'").fetchone()[0] == 0
    # In the meantime the person edits the plan and removes an original source.
    memory.save_task_plan("goal", {"plan": ["更新后的正式步骤"], "draft_plan": {"plan": ["后来新草案"]}})
    store.delete_material("goal", inputs["resume_id"])
    # An unrelated after-crash change can't masquerade as confirming new work.
    client = make_client()
    resumed = client.get(ROOT + "/" + proposed["id"]).raise_for_status().json()
    assert resumed["status"] == "confirmed" and resumed["receipt"]["added"] == len(add)
    assert not resumed["evidence"]
    assert approve(client, proposed).status_code == 200
    assert memory.get_task_plan_data("goal")["plan"] == ["更新后的正式步骤"]
    assert memory.get_task_plan_data("goal")["draft_plan"] == {"plan": ["后来新草案"]}
    assert approve(client, proposed, approval="f"*64).status_code == 409


def test_modified_material_snapshot_or_plan_fails_closed(env):
    client, inputs, _, bank, _ = env
    memory.save_task_plan("goal", {"plan":["原步骤"], "draft_plan":{"plan":["另一个旧草案"]}})
    old = draft(client, inputs)
    memory.save_task_plan("goal", {"draft_plan":{"plan":["另一个新草案"]}})
    assert "已改变" in client.get(ROOT+"/"+old["id"]).json()["blocked_reason"]
    assert approve(client, old).status_code == 409
    assert memory.get_task_plan_data("goal")["plan"] == ["原步骤"]

    run = started(client, {**inputs,"operation_id":str(uuid4())})
    evidence = advance(client, run)
    with sqlite3.connect(store.DB_PATH) as db:
        db.execute("UPDATE materials SET sections=? WHERE goal_id='goal' AND id=?",
                   (json.dumps([{"location":"修改","text":"新的 SQLite 经验"}]), inputs["resume_id"]))
    stale = client.get(ROOT+"/"+run["id"]).raise_for_status().json()
    assert stale["status"] == "stale" and stale["evidence"] is None
    assert client.post(f"{ROOT}/{run['id']}/steps/questions", json={"revision":evidence["revision"]}).status_code == 409
    assert client.get(f"{ROOT}/{run['id']}/citations/R1").status_code == 409

    run2 = started(client, {**inputs,"operation_id":str(uuid4())})
    with sqlite3.connect(bank) as db:
        db.execute("UPDATE knowledge SET question='different same-release text' WHERE id='fts5'")
    assert client.get(ROOT+"/"+run2["id"]).json()["status"] == "stale"


def test_replay_recomputes_without_checkpoints_or_plan_writes(env, monkeypatch):
    client, inputs, *_ = env
    run = draft(client, inputs)
    seen = []
    execute = jd_runs._execute

    def tracked(run, phase, *args, **kwargs):
        seen.append(phase)
        return execute(run, phase, *args, **kwargs)

    def denied(*_):
        raise AssertionError("replay may not commit plan or checkpoint")

    monkeypatch.setattr(jd_runs, "_execute", tracked)
    monkeypatch.setattr(jd_runs, "_record", denied)
    monkeypatch.setattr(local_append, "append_once", denied)
    payload = client.post(f"{ROOT}/{run['id']}/replay").raise_for_status().json()
    assert payload["dry_run"] is True and payload["plan_written"] is False and payload["checkpoint_written"] is False
    assert seen == ["evidence", "questions", "draft"]
    assert payload["matches_saved"] == {"evidence": True, "questions": True, "draft": True}
    assert "候选人合成简历" not in str(payload) and "SQLite" not in str(payload)
    assert memory.get_task_plan_data("goal") == {}


def test_model_timeout_falls_back_to_one_step_only_with_explicit_consent(env, monkeypatch):
    client, inputs, *_ = env
    run = started(client, inputs)
    seen = []

    class SlowModel:
        def with_structured_output(self, schema):
            assert schema is jd_advice.ModelChoice
            return self

        async def ainvoke(self, messages):
            seen.append(json.loads(messages[-1].content))
            await asyncio.sleep(10)
            pytest.fail("timeout should cancel the model call")

    def make(**options):
        assert options == {"role": "router", "max_tokens": 96, "max_retries": 0}
        return SlowModel()

    monkeypatch.setattr(jd_advice, "create_chat_model", make)
    monkeypatch.setattr(jd_advice, "TIMEOUT_SECONDS", 0.1)
    url = f"{ROOT}/{run['id']}/choose-next"
    assert client.post(url, json={"revision": 0, "consent": False}).status_code == 422
    assert seen == []
    chosen = client.post(url, json={"revision": 0, "consent": True}).raise_for_status().json()
    assert seen == [{"phase": "evidence", "completed_steps": 0, "requirements_found": 0,
                     "direct_resume_evidence": 0, "original_questions": 0}]
    assert chosen["provider_used"] is False and chosen["executed"] is True
    assert chosen["run"]["next_step"] == "questions" and chosen["run"]["revision"] == 1
    assert chosen["run"]["events"][0]["trace"]["selected_by"] == "local_fallback"
    assert memory.get_task_plan_data("goal") == {}
    assert client.post(url, json={"revision": 0, "consent": True}).status_code == 409
    assert len(seen) == 1


def test_repeated_true_failure_does_not_run_tools_forever(env, monkeypatch):
    client, inputs, *_ = env
    run = started(client, inputs)
    calls = []

    def fail(*args, **kwargs):
        calls.append(1)
        raise jd_tools.ToolFailure("bank_unavailable")

    monkeypatch.setattr(jd_runs, "_execute", fail)
    route = f"{ROOT}/{run['id']}/steps/evidence"
    statuses = [client.post(route, json={"revision": 0}).status_code for _ in range(4)]
    assert statuses == [503, 503, 503, 409] and calls == [1, 1, 1]
    current = client.get(f"{ROOT}/{run['id']}").raise_for_status().json()
    assert current["revision"] == 0 and current["events"] == []
    assert current["failures"][0]["attempts"] == 3
    assert set(current["failures"][0]) == {"step", "last_at", "code", "attempts"}


def test_saved_unconfirmed_old_workflow_cannot_confirm_after_rule_upgrade(env, monkeypatch):
    client, inputs, _, _, _ = env
    from app.prep import jd_runs

    with monkeypatch.context() as old:
        old.setattr(jd_runs, "_WORKFLOW_VERSION", jd_runs._WORKFLOW_VERSION - 1)
        legacy = draft(client, inputs)
    summaries = client.get(ROOT).json()
    current = next(row for row in summaries if row["id"] == legacy["id"])
    assert current["status"] == "stale"
    assert client.post(f"{ROOT}/{legacy['id']}/confirm",
                       json={"approval": legacy["draft"]["approval"], "consent": True}).status_code == 409
    assert not memory.has_task_plan("goal")


def test_run_list_marks_removed_material_without_opening_old_excerpts(env):
    client, inputs, _, _, _ = env
    run = started(client, inputs)
    store.delete_material("goal", inputs["resume_id"])
    listed = {row["id"]: row for row in client.get(ROOT).json()}
    assert listed[run["id"]]["status"] == "stale"
    assert "evidence" not in listed[run["id"]] and "draft" not in listed[run["id"]]
