from datetime import datetime
import json
import shutil
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from scripts import seed_local_showcase as seed

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def demo(tmp_path):
    spec = seed._json(seed.ROOT / seed.SPEC)
    db = seed.ROOT / "data" / "knowledge.db"
    task, files, summary = seed.build_fixture(spec, seed._catalog(db), datetime.now())
    return task, files, summary, spec


def test_install_only_appends_and_does_not_touch_live_entries(tmp_path, demo):
    task, files, summary, spec = demo
    index = tmp_path / seed.INDEX
    index.parent.mkdir()
    original = b'[\n    {"id":"personal","title":"private marker","updated_at":"2026-12-01"}\n]\n'
    index.write_bytes(original)
    personal_progress = tmp_path / "interview_goal_progress/local_user.json"
    personal_progress.parent.mkdir()
    personal_progress.write_bytes(b'{"schema_version":2,"goals":{"personal":{}}}')
    assert seed.install(tmp_path, task, files, apply=False) == "preview_only"
    assert index.read_bytes() == original
    assert seed.install(tmp_path, task, files, apply=True) == "installed"
    assert index.read_bytes().startswith(original[:original.rindex(b"]")])
    assert json.loads(index.read_bytes())[0] == json.loads(original)[0]
    assert personal_progress.read_bytes() == b'{"schema_version":2,"goals":{"personal":{}}}'
    note = tmp_path / "notes/task" / f'{spec["goalId"]}.md'
    note.write_text("This demo user's later edit stays.", encoding="utf-8")
    written = index.read_bytes()
    assert seed.install(tmp_path, task, files, apply=True) == "already_installed"
    assert index.read_bytes() == written
    assert note.read_text() == "This demo user's later edit stays."
    assert len(summary["report_ids"]) == 4


def test_orphan_or_same_id_without_label_is_never_replaced(tmp_path, demo):
    task, files, _, _ = demo
    note_path = tmp_path / next(iter(files))
    note_path.parent.mkdir(parents=True)
    note_path.write_bytes(b'existing')
    with pytest.raises(seed.SeedError, match="未发布样例"):
        seed.install(tmp_path, task, files, apply=True)
    assert note_path.read_bytes() == b'existing'
    index = tmp_path / seed.INDEX
    index.parent.mkdir()
    index.write_text(json.dumps([{"id": task["id"], "title": "ordinary"}]))
    with pytest.raises(seed.SeedError, match="已经|已存在"):
        seed.install(tmp_path, task, files, apply=True)
    assert note_path.read_bytes() == b'existing'


def test_changed_index_rolls_back_only_new_files(tmp_path, demo, monkeypatch):
    task, files, _, _ = demo
    index = tmp_path / seed.INDEX
    index.parent.mkdir()
    index.write_bytes(b'[]')
    original_stage = seed._stage
    def concurrent_change(path, data, mode):
        result = original_stage(path, data, mode)
        if path == index:
            index.write_bytes(b'[{"id":"concurrent-goal"}]')
        return result
    monkeypatch.setattr(seed, "_stage", concurrent_change)
    with pytest.raises(seed.SeedError, match="并发修改"):
        seed.install(tmp_path, task, files, apply=True)
    assert index.read_bytes() == b'[{"id":"concurrent-goal"}]'
    assert not any((tmp_path / name).exists() for name in files)


def test_existing_api_reads_and_exact_practice_keep_goal_scope(tmp_path, demo, monkeypatch):
    from app.api import interview, notes, tasks
    from app.core import memory
    from app.interview import progress, report_store, session_store, workflow
    from app.knowledge.snapshot import snapshot_manager

    task, files, summary, spec = demo
    seed.install(tmp_path, task, files, apply=True)
    monkeypatch.setattr(memory, "TASK_INDEX_PATH", str(tmp_path / seed.INDEX))
    monkeypatch.setattr(memory, "NOTES_DIR", str(tmp_path / "notes"))
    monkeypatch.setattr(progress, "GOAL_PROGRESS_DIR", str(tmp_path / "interview_goal_progress"))
    monkeypatch.setattr(progress, "PROGRESS_DIR", str(tmp_path / "unused"))
    monkeypatch.setattr(report_store, "REPORT_DIR", str(tmp_path / "interview_reports"))
    monkeypatch.setattr(session_store, "SESSION_DIR", str(tmp_path / "interview_sessions"))
    monkeypatch.setattr(snapshot_manager, "current_path", tmp_path / "no-release-pointer")
    bundled_copy = tmp_path / "bundled-demo.db"
    shutil.copyfile(seed.ROOT / "data/knowledge.db", bundled_copy)
    monkeypatch.setattr(snapshot_manager, "bundled_db_path", bundled_copy)
    def model_must_not_run(*args, **kwargs):
        raise AssertionError("fixture reads and exact question selection must not call any model")
    monkeypatch.setattr(workflow, "create_chat_model", model_must_not_run)
    app = FastAPI()
    app.include_router(tasks.router)
    app.include_router(notes.router, prefix="/notes")
    app.include_router(interview.router, prefix="/interview")
    scope = {"goal_id": spec["goalId"], "user_id": spec["userId"]}
    with TestClient(app) as client:
        assert "演示" in client.get(f'/tasks/{spec["goalId"]}').json()["title"]
        assert client.get("/interview/progress").json()["total_attempted"] == 0
        assert not client.get("/interview/reports").json()["reports"]
        assert client.get("/interview/progress", params={"goal_id": "other-synthetic"}).json()["total_attempted"] == 0
        page = client.get("/interview/progress", params=scope).json()
        assert (page["total_attempted"], len(page["study_days"])) == (11, 8)
        assert len(page["wrong_questions"]) == 6
        assert page["review_due_count"] >= 3
        reports = client.get("/interview/reports", params=scope).json()["reports"]
        assert len(reports) == 4
        assert sum(item["answered_count"] for item in reports) == 14 < summary["attempts"] == 20
        assert all(item["user_id"] == spec["userId"] and item["goal_id"] == spec["goalId"] for item in reports)
        note = client.get("/notes/task", params={"task_id": spec["goalId"]}).json()
        assert note["planChecklist"] == {"0": True, "1": True, "2": False, "3": False, "4": False}
        report = client.get(f'/interview/reports/{reports[0]["report_id"]}').json()
        q = report["question_results"][0]
        response = client.post("/interview/start", json={**scope, "question_id": q["question_id"]})
        assert response.status_code == 200, response.text
        assert response.json()["question"] == q["question"]
        session = session_store.load_session(response.json()["session_id"])
        assert session.user_id == spec["userId"] and session.goal_id == spec["goalId"]
