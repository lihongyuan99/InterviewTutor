"""Interview-goal workspace compatibility and isolation tests."""

import asyncio
import json
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import memory
from app.interview.models import AnswerRequest, EvaluationResult, StartRequest
from app.interview.progress import GoalProgressStore, ProgressStore


def _isolate_task_index(monkeypatch, tmp_path):
    index_dir = tmp_path / "task_index"
    monkeypatch.setattr(memory, "TASK_INDEX_DIR", str(index_dir))
    monkeypatch.setattr(memory, "TASK_INDEX_PATH", str(index_dir / "tasks.json"))


def test_legacy_task_is_normalized_without_rewriting(monkeypatch, tmp_path):
    _isolate_task_index(monkeypatch, tmp_path)
    raw = [{"id": "task_old", "title": "旧学习", "icon": "📚", "status": "active"}]
    path = Path(memory.TASK_INDEX_PATH)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    before = path.read_text(encoding="utf-8")

    task = memory.get_task("task_old")

    assert task is not None
    assert task["kind"] == "legacy_learning"
    assert task["target_role"] is None
    assert task["target_companies"] == []
    assert path.read_text(encoding="utf-8") == before


def test_goal_validation_server_title_and_single_read(monkeypatch, tmp_path):
    from fastapi import HTTPException
    from app.api.tasks import TaskUpsertRequest, get_task, upsert_task

    _isolate_task_index(monkeypatch, tmp_path)

    with pytest.raises(HTTPException) as caught:
        asyncio.run(upsert_task(TaskUpsertRequest(task_id="goal_missing", kind="interview_goal")))
    assert caught.value.status_code == 400

    created = asyncio.run(upsert_task(TaskUpsertRequest(
        task_id="goal_1",
        kind="interview_goal",
        title="客户端标题不应生效",
        target_role="AI Agent 工程师",
        target_companies=["字节", "阿里"],
        interview_date="2026-09-01",
        experience_level="intermediate",
    )))
    assert created.title == "字节 · AI Agent 工程师"
    assert created.kind == "interview_goal"

    loaded = asyncio.run(get_task("goal_1"))
    assert loaded.id == created.id
    assert loaded.target_companies == ["字节", "阿里"]
    assert loaded.interview_date == "2026-09-01"


def test_goal_progress_isolation_and_global_aggregation(monkeypatch, tmp_path):
    from app.interview import workflow

    monkeypatch.setattr("app.interview.progress.PROGRESS_DIR", str(tmp_path / "legacy"))
    monkeypatch.setattr("app.interview.progress.GOAL_PROGRESS_DIR", str(tmp_path / "v2"))
    monkeypatch.setattr(workflow, "_aggregate_dimension_stats", lambda items: [])
    monkeypatch.setattr(workflow, "_aggregate_wrong_questions", lambda items: [])
    monkeypatch.setattr(workflow, "_aggregate_weak_dimensions", lambda items: [])

    common = dict(question_id="same-question", scores={}, missing_points=[])
    ProgressStore("tester").record_attempt(overall_level=2, **common)
    GoalProgressStore("tester", "goal-a").record_attempt(overall_level=3, **common)
    GoalProgressStore("tester", "goal-b").record_attempt(overall_level=5, **common)

    goal_a = workflow.get_progress(user_id="tester", goal_id="goal-a")
    goal_b = workflow.get_progress(user_id="tester", goal_id="goal-b")
    global_progress = workflow.get_progress(user_id="tester")

    assert goal_a["total_attempted"] == 1
    assert goal_b["total_attempted"] == 1
    assert goal_a["average_mastery"] != goal_b["average_mastery"]
    assert global_progress["total_attempted"] == 3
    document = json.loads((tmp_path / "v2" / "tester.json").read_text(encoding="utf-8"))
    assert document["schema_version"] == 2
    assert set(document["goals"]) == {"goal-a", "goal-b"}


def _patch_interview_runtime(monkeypatch, tmp_path, question_total=8):
    from app.interview import workflow
    from app.knowledge.schema import InterviewQuestion

    monkeypatch.setattr("app.interview.progress.GOAL_PROGRESS_DIR", str(tmp_path / "progress"))
    monkeypatch.setattr("app.interview.session_store.SESSION_DIR", str(tmp_path / "sessions"))
    monkeypatch.setattr("app.interview.report_store.REPORT_DIR", str(tmp_path / "reports"))
    monkeypatch.setattr(workflow.memory, "get_task", lambda goal_id: {
        "id": goal_id,
        "kind": "interview_goal",
        "target_role": "AI Agent 工程师",
        "target_companies": [],
    })

    questions = []
    full = {}
    for index in range(question_total):
        question_id = f"q-{index}"
        dimension = f"dim-{index}"
        questions.append({
            "id": question_id,
            "dimension": dimension,
            "dimension_label": f"维度 {index}",
            "question": f"问题 {index}",
            "expert_answer": f"专家答案 {index}",
            "gap_analysis": f"差距 {index}",
            "key_points": [f"要点 {index}"],
            "source_file": "01-architecture-design/index.md",
        })
        full[question_id] = InterviewQuestion(
            id=question_id,
            dimension=dimension,
            dimension_label=f"维度 {index}",
            question=f"问题 {index}",
            source="测试",
            novice_answer="新手回答",
            expert_answer=f"专家答案 {index}",
            gap_analysis=f"差距 {index}",
            key_points=[f"要点 {index}"],
            source_file="test.md",
        )

    def pick(*args, **kwargs):
        excluded_ids = kwargs.get("exclude_ids") or set()
        excluded_dimensions = kwargs.get("exclude_dimensions") or set()
        return next((item for item in questions if item["id"] not in excluded_ids and item["dimension"] not in excluded_dimensions), None)

    async def call_llm(system_prompt, user_prompt=""):
        return next((item["question"] for item in questions if item["question"] in system_prompt), "面试问题")

    async def call_structured(system_prompt, user_prompt=""):
        return EvaluationResult(
            overall_level=3,
            correctness=3,
            depth=3,
            tradeoff_reasoning=3,
            engineering_evidence=3,
            clarity=3,
            strengths=["结构清晰"],
            missing_points=["量化证据"],
            improvement_advice=["补充指标"],
            mastery_delta=0.0,
        )

    monkeypatch.setattr(workflow, "_pick_question", pick)
    monkeypatch.setattr(workflow, "_call_llm", call_llm)
    monkeypatch.setattr(workflow, "_call_structured", call_structured)
    monkeypatch.setattr("app.knowledge.get_question", lambda question_id, **kwargs: full.get(question_id))
    return workflow


def test_selected_practice_restores_answer_and_review(monkeypatch, tmp_path):
    from app.api import interview

    workflow = _patch_interview_runtime(monkeypatch, tmp_path)
    monkeypatch.setattr(workflow, "_aggregate_dimension_stats", lambda items: [])
    app = FastAPI()
    app.include_router(interview.router, prefix="/interview")
    selected = {"goal_id": "goal-practice", "mode": "practice", "question_id": "q-3"}
    with TestClient(app) as client:
        started = client.post("/interview/start", json=selected).json()
        assert started["question_id"] == "q-3"
        assert started["dimension"] == "dim-3"
        assert "expert_answer" not in started
        session_id = started["session_id"]
        session_url = f"/interview/session/{session_id}"
        awaiting = client.get(session_url).json()
        assert awaiting["question_id"] == "q-3"
        assert "evaluation" not in awaiting and "expert_answer" not in awaiting

        submission = _submission(started, "我的回答")
        scored = client.post("/interview/answer", json=submission).json()
        restored = client.get(session_url).json()
        assert restored["phase"] == "reviewing"
        assert restored["question"] == started["question"]
        assert restored["last_answer"] == submission["answer"]
        assert restored["evaluation"] == scored["evaluation"]
        assert restored["followup"] == scored["followup"]
        assert restored["evaluation"]["missing_points"] == ["量化证据"]
        assert "expert_answer" not in restored
        review = client.post("/interview/review", json={"session_id": session_id}).json()
        assert review["phase"] == "completed"
        assert review["expert_answer"] == "专家答案 3"
        progress = client.get("/interview/progress", params={"goal_id": selected["goal_id"]}).json()
        assert progress["total_attempted"] == 1
        assert progress["study_days"] == [scored["progress"]["last_reviewed_at"][:10]]
        assert client.post("/interview/start", json=selected).json()["question_id"] == "q-3"


def test_invalid_question_selection_never_falls_back_to_random(monkeypatch, tmp_path):
    from app.api import interview

    _patch_interview_runtime(monkeypatch, tmp_path)
    app = FastAPI()
    app.include_router(interview.router, prefix="/interview")
    with TestClient(app) as client:
        missing = client.post("/interview/start", json={"goal_id": "goal-a", "question_id": "q-999"})
        assert missing.status_code == 404
        for mode in ["diagnostic", "mock", "review"]:
            rejected = client.post(
                "/interview/start", json={"goal_id": "goal-a", "question_id": "q-3", "mode": mode},
            )
            assert rejected.status_code == 422
    assert not (tmp_path / "sessions").exists()


def test_study_days_preserve_legacy_dates_and_deduplicate_attempts(monkeypatch, tmp_path):
    from app.interview import workflow

    monkeypatch.setattr("app.interview.progress.PROGRESS_DIR", str(tmp_path / "legacy"))
    monkeypatch.setattr("app.interview.progress.GOAL_PROGRESS_DIR", str(tmp_path / "goals"))
    monkeypatch.setattr(workflow, "_aggregate_dimension_stats", lambda items: [])
    monkeypatch.setattr(workflow, "_aggregate_wrong_questions", lambda items: [])
    old = {"q-0": {"question_id": "q-0", "last_reviewed_at": "2024-01-03 14:00:00"}}
    (tmp_path / "goals").mkdir()
    (tmp_path / "goals" / "tester.json").write_text(
        json.dumps({"schema_version": 2, "goals": {"goal-a": old}}), encoding="utf-8",
    )
    assert workflow.get_progress("tester", goal_id="goal-a")["study_days"] == ["2024-01-03"]

    args = dict(question_id="q-0", overall_level=3, scores={}, missing_points=[])
    first = GoalProgressStore("tester", "goal-a").record_attempt(**args)
    second = GoalProgressStore("tester", "goal-a").record_attempt(**args)
    legacy = ProgressStore("tester").record_attempt(**args)
    days = sorted({"2024-01-03", first.last_reviewed_at[:10], second.last_reviewed_at[:10]})
    assert second.study_days == days
    assert workflow.get_progress("tester", goal_id="goal-a")["daily_questions"] == dict.fromkeys(days, 1)
    assert legacy.study_days == [legacy.last_reviewed_at[:10]]
    assert workflow.get_progress("tester", goal_id="goal-b")["study_days"] == []
    assert workflow.get_progress("tester")["study_days"] == sorted(set(days + legacy.study_days))


def test_diagnostic_is_three_distinct_questions_and_updates_baseline(monkeypatch, tmp_path):
    workflow = _patch_interview_runtime(monkeypatch, tmp_path)

    async def run_flow():
        started = await workflow.start_session(StartRequest(goal_id="goal-diag", mode="diagnostic"))
        assert started["question_count"] == 3
        session_id = started["session_id"]
        responses = []
        view = started
        for index in range(3):
            response = await workflow.submit_answer(AnswerRequest(**_submission(view, f"回答 {index}")))
            responses.append(response)
            view = response
        return session_id, responses

    session_id, responses = asyncio.run(run_flow())
    assert all("evaluation" in item for item in responses)
    assert responses[-1]["phase"] == "completed"
    assert responses[-1]["report"]["answered_count"] == 3
    assert len(GoalProgressStore("local_user", "goal-diag").all()) == 3
    restored = workflow.get_session_view(session_id)
    assert restored["phase"] == "completed"
    assert restored["report"]["mode"] == "diagnostic"


def test_mock_five_questions_hides_scores_until_final_report(monkeypatch, tmp_path):
    workflow = _patch_interview_runtime(monkeypatch, tmp_path)

    async def run_flow():
        started = await workflow.start_session(StartRequest(goal_id="goal-mock", mode="mock", question_count=5))
        assert started["question_count"] == 5
        session_id = started["session_id"]
        intermediate = []
        view = started
        for index in range(5):
            response = await workflow.submit_answer(AnswerRequest(**_submission(view, f"回答 {index}")))
            view = response
            if index < 4:
                intermediate.append(response)
            else:
                final = response
        return session_id, intermediate, final

    session_id, intermediate, final = asyncio.run(run_flow())
    for response in intermediate:
        assert response["phase"] == "awaiting_answer"
        assert "evaluation" not in response
        assert "progress" not in response
        assert "expert_answer" not in response
        assert "missing_points" not in response
    assert final["phase"] == "completed"
    assert final["report"]["answered_count"] == 5
    assert final["report"]["question_count"] == 5
    assert workflow.get_session_view(session_id)["report"]["overall_level"] == 3.0


def test_mock_refresh_restore_and_early_end(monkeypatch, tmp_path):
    workflow = _patch_interview_runtime(monkeypatch, tmp_path)

    async def run_flow():
        started = await workflow.start_session(StartRequest(goal_id="goal-partial", mode="mock", question_count=5))
        session_id = started["session_id"]
        restored_before = workflow.get_session_view(session_id)
        await workflow.submit_answer(AnswerRequest(**_submission(started, "完成一题")))
        partial = workflow.end_session(session_id)
        return restored_before, partial

    restored_before, partial = asyncio.run(run_flow())
    assert restored_before["phase"] == "awaiting_answer"
    assert restored_before["question"]
    assert partial["report"]["completed"] is False
    assert partial["report"]["answered_count"] == 1


def _submission(view, answer="虚构回答"):
    return {**{key: view[key] for key in ("session_id", "question_id", "round", "attempt_id")}, "answer": answer}


def test_timeout_keeps_original_round_and_never_reports_a_fake_grade(monkeypatch, tmp_path):
    from app.api import interview

    workflow = _patch_interview_runtime(monkeypatch, tmp_path)
    baseline = workflow._call_structured
    calls = []

    async def flaky(*args):
        calls.append(1)
        if len(calls) == 1:
            raise TimeoutError("not public")
        return await baseline(*args)

    monkeypatch.setattr(workflow, "_call_structured", flaky)
    app = FastAPI()
    app.include_router(interview.router, prefix="/interview")
    with TestClient(app) as client:
        d = client.post("/interview/start", json={"goal_id": "goal", "mode": "mock", "question_count": 3}).json()
        payload = _submission(d)
        session_url = "/interview/session/" + d["session_id"]
        r = client.post("/interview/answer", json=payload)
        assert r.status_code == 503 and "not public" not in r.text
        assert GoalProgressStore("local_user", "goal").all() == []
        assert client.get("/interview/reports?goal_id=goal").json()["reports"] == []
        refreshed = client.get(session_url).json()
        assert refreshed["round"] == 1 and refreshed["pending_answer"] == payload["answer"]
        assert refreshed["attempt_id"] == payload["attempt_id"]
        assert "evaluation" not in refreshed and "expert_answer" not in refreshed
        assert "expert_answer" not in client.post("/interview/review", json=payload).json()
        assert client.post("/interview/session/end", json=payload).json().get("error")
        r = client.post("/interview/answer", json=payload)
        assert r.status_code == 200 and r.json()["round"] == 2
        assert client.post("/interview/answer", json=payload).json() == r.json()
        assert client.post("/interview/answer", json={**payload, "answer": "来自旧窗口"}).status_code == 409
        assert not client.get(session_url).json().get("pending_answer")
        assert len(calls) == 2
        assert len(GoalProgressStore("local_user", "goal").all()) == 1
        first = client.post("/interview/session/end", json=payload).json()
        second = client.post("/interview/session/end", json=payload).json()
        assert first == second and first["report"]["answered_count"] == 1
        assert len(client.get("/interview/reports?goal_id=goal").json()["reports"]) == 1


def test_parallel_submit_one_evaluation_and_no_repeat_progress(monkeypatch, tmp_path):
    from app.api import interview
    from concurrent.futures import ThreadPoolExecutor

    workflow = _patch_interview_runtime(monkeypatch, tmp_path)
    baseline = workflow._call_structured
    calls = []

    async def delayed(*args):
        calls.append(1)
        await asyncio.sleep(.05)
        return await baseline(*args)

    monkeypatch.setattr(workflow, "_call_structured", delayed)
    app = FastAPI()
    app.include_router(interview.router, prefix="/interview")
    with TestClient(app) as client:
        start = client.post("/interview/start", json={"goal_id": "goal", "mode": "mock", "question_count": 3}).json()
        payload = _submission(start)
        with ThreadPoolExecutor(4) as pool:
            replies = list(pool.map(lambda _: client.post("/interview/answer", json=payload), range(4)))
        assert [r.status_code for r in replies] == [200] * 4
        assert all(r.json() == replies[0].json() for r in replies)
        assert replies[0].json()["round"] == 2
        assert len(calls) == 1 and len(GoalProgressStore("local_user", "goal").all()) == 1


def test_reopened_legacy_session_has_stable_identity(monkeypatch, tmp_path):
    from app.api import interview
    from app.interview.session_store import save_session
    from app.interview.models import InterviewSession

    workflow = _patch_interview_runtime(monkeypatch, tmp_path)
    save_session(InterviewSession(
        session_id="legacy", goal_id="goal", mode="practice", phase="awaiting_answer",
        current_question_id="q-3", current_question="原来看到的问题", question_round=1,
    ))
    app = FastAPI()
    app.include_router(interview.router, prefix="/interview")
    with TestClient(app) as client:
        url = "/interview/session/legacy"
        legacy = client.get(url).json()
        assert legacy["attempt_id"] == client.get(url).json()["attempt_id"]
        assert client.post("/interview/answer", json={"session_id": "legacy", "answer": "信息不全"}).status_code == 422
        result = client.post("/interview/answer", json=_submission(legacy))
        assert result.status_code == 200 and result.json()["phase"] == "reviewing"
        assert workflow.get_session("legacy").answers[0]["question"] == "原来看到的问题"


def test_progress_commit_is_idempotent_after_partial_save(monkeypatch, tmp_path):
    workflow = _patch_interview_runtime(monkeypatch, tmp_path)

    async def attempt():
        start = await workflow.start_session(StartRequest(goal_id="goal", mode="mock", question_count=3))
        req = AnswerRequest(**_submission(start))
        old = workflow.save_session

        def fail_late(session):
            if session.submission_receipts:
                raise OSError("synthetic process interruption at final write")
            old(session)

        with monkeypatch.context() as m:
            m.setattr(workflow, "save_session", fail_late)
            with pytest.raises(OSError):
                await workflow.submit_answer(req)
        store = GoalProgressStore("local_user", "goal")
        assert store.get(start["question_id"]).attempts == 1
        assert (await workflow.submit_answer(req))["round"] == 2
        assert GoalProgressStore("local_user", "goal").get(start["question_id"]).attempts == 1

    asyncio.run(attempt())


def test_quick_start_uses_bundle_without_model_or_company(monkeypatch, tmp_path):
    workflow = _patch_interview_runtime(monkeypatch, tmp_path)
    memory.upsert_task("goal", "Agent", "🎯", kind="interview_goal",
                       target_role="Agent 应用工程师", target_companies=["没有题目的公司"])
    seen = []
    model_calls = []
    fetch = workflow._pick_question

    def pick(dimensions, companies, *args, **kwargs):
        seen.append(companies)
        return fetch(dimensions, companies, *args, **kwargs)

    async def no_model(*_):
        model_calls.append(1)
        return "不能出现的改写"

    monkeypatch.setattr(workflow, "_pick_question", pick)
    monkeypatch.setattr(workflow, "_call_llm", no_model)
    started = asyncio.run(workflow.start_session(StartRequest(goal_id="goal", quick_start=True)))
    assert started["phase"] == "awaiting_answer" and started["attempt_id"]
    assert started["question"] == "问题 0" and seen == [[]] and not model_calls


def test_plan_proposal_does_not_change_formal_plan_until_confirm(monkeypatch, tmp_path):
    from app.api import task_plan as task_plan_api
    from app.api.task_plan import TaskPlanConfirmRequest, TaskPlanProposalRequest

    _isolate_task_index(monkeypatch, tmp_path)
    monkeypatch.setattr(memory, "NOTES_DIR", str(tmp_path / "notes"))
    memory.upsert_task(
        "goal-plan",
        "AI Agent 工程师",
        "🎯",
        kind="interview_goal",
        target_role="AI Agent 工程师",
        target_companies=[],
    )
    formal = {"taskTitle": "AI Agent 工程师", "plan": ["正式步骤"], "overallSummary": "正式计划"}
    memory.save_task_plan("goal-plan", formal)
    proposal = {"taskTitle": "模型生成标题", "plan": ["草案步骤"], "overallSummary": "草案"}
    monkeypatch.setattr(task_plan_api, "generate_task_plan_from_state", lambda *args, **kwargs: proposal)

    asyncio.run(task_plan_api.propose_task_plan(TaskPlanProposalRequest(task_id="goal-plan", source="goal_setup")))
    after_proposal = memory.get_task_plan_data("goal-plan")
    assert after_proposal["plan"] == ["正式步骤"]
    assert after_proposal["overallSummary"] == "正式计划"
    assert after_proposal["draft_plan"]["plan"] == ["草案步骤"]

    asyncio.run(task_plan_api.confirm_task_plan(TaskPlanConfirmRequest(task_id="goal-plan", plan=proposal)))
    after_confirm = memory.get_task_plan_data("goal-plan")
    assert after_confirm["plan"] == ["草案步骤"]
    assert after_confirm["draft_plan"] is None
    assert after_confirm["taskTitle"] == "AI Agent 工程师"
