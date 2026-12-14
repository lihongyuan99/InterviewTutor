"""Scenario contract for local JD prep. Run with pytest; all fixtures are fictitious."""

from contextlib import closing
import asyncio
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

import httpx
from langchain_openai import ChatOpenAI

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.api import jd_preparation, prep_workspace
from app.core import context_rag, llm_factory, memory, profile_store, tools
from app.knowledge.snapshot import KnowledgeSnapshotManager
from app.prep import jd_runs, pack, source_versions, store
from app.utils import file_io


_RESUME = "Python 测试服务：合成端到端对照，记录 18 个测试。\n私有测试正文，不能写入回执。"
_JD = "熟悉 Python 服务开发，掌握 Docker 部署流程，能够独立开发 React 状态页面。"
_GOAL = "goal_demo_baseline"


def _fake_bank(manager, key, questions):
    location = manager.releases_dir / key
    (location / "source").mkdir(parents=True)
    (location / "manifest.json").write_text("{}", encoding="utf-8")
    path = location / "knowledge.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE knowledge (id TEXT PRIMARY KEY, question TEXT, dimension TEXT, tags TEXT, source_file TEXT)")
        db.executemany("INSERT INTO knowledge VALUES (?, ?, 'engineering', ?, ?)", [
            (qid, question, json.dumps(tags), "fixture-bank.md") for qid, question, tags in questions
        ])
    return path


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "fixture-workspace.sqlite3")
    monkeypatch.setattr(memory, "NOTES_DIR", str(tmp_path / "fixture-notes"))
    monkeypatch.setattr(memory, "MEMORY_DIR", str(tmp_path / "fixture-sessions"))
    monkeypatch.setattr(memory, "get_task", lambda goal: {"kind": "interview_goal", "id": goal}
                        if goal in (_GOAL, "another_goal") else None)

    def forbidden(*args, **kwargs):
        pytest.fail("standalone JD workflow read old memory or called a provider/search")

    for module, attr in [
        (memory, "load_session"), (memory, "get_task_note"), (profile_store, "load_profile"),
        (context_rag, "build_context"), (tools, "_search_once"), (llm_factory, "create_chat_model"), (pack, "model_actions"),
    ]:
        monkeypatch.setattr(module, attr, forbidden)

    manager = KnowledgeSnapshotManager(runtime_dir=tmp_path / "fixture-bank")
    old = _fake_bank(manager, "fixture-frozen", [
        ("engineering-如何比较并发-01234567", "如何比较 Python 并发和并行的取舍？", ["Python"]),
        ("prior-docker", "如何回滚 Docker 部署？", ["Docker"]),
        ("prior-react", "如何分层管理 React 状态？", ["React"]),
    ])
    _fake_bank(manager, "fixture-newer", [
        ("new-python", "新版 Python 题且不能悄悄切入旧任务", ["Python"]),
    ])
    sparse = _fake_bank(manager, "fixture-sparse", [
        ("sql-only", "描述 SQLite WAL 检查点。", ["SQLite"]),
    ])
    manager.activate("fixture-frozen")
    monkeypatch.setattr(jd_runs, "snapshot_manager", manager, raising=False)
    monkeypatch.setattr(pack, "snapshot_manager", manager)
    monkeypatch.setattr(source_versions, "snapshot_manager", manager)

    def new_client():
        app = FastAPI()
        app.include_router(prep_workspace.router)
        app.include_router(jd_preparation.router)
        return TestClient(app, base_url="http://127.0.0.1:8201", raise_server_exceptions=False)

    file_io.save_json({
        "task_id": _GOAL, "conversation_summary": "OLD_SHORT_SUMMARY_SENTINEL", "messages": [],
    }, memory._get_session_path(_GOAL + "__fixture"))
    r = store.add_material(_GOAL, "resume", "合成应聘者-测试简历.md", "md", [
        {"location": "合成案例", "text": _RESUME},
    ])
    jd = store.add_material(_GOAL, "jd", "合成岗位 JD.txt", "paste", [{"location": "合成岗位", "text": _JD}])
    alt = store.add_material("another_goal", "resume", "another scope", "text", [
        {"location": "另一目标", "text": "外部目标不应进入这轮。"},
    ])
    unused = store.add_material(_GOAL, "reference", "unselected file", "text", [
        {"location": "未选择", "text": "合成未选附件 NOT_SELECTED_SENTINEL。"},
    ])
    plan_path = Path(memory._get_task_plan_path(_GOAL))
    notes_path = Path(memory._get_task_note_path(_GOAL))
    file_io.save_json({"taskTitle": "合成学习计划", "plan": ["保留我已有的一项训练"],
                       "planChecklist": {"0": True}}, str(plan_path))
    notes_path.parent.mkdir(parents=True, exist_ok=True)
    notes_path.write_text("手写原始笔记 KEEP_NOTE_SENTINEL", encoding="utf-8")
    return SimpleNamespace(new_client=new_client, http=new_client(), base=f"/goals/{_GOAL}/prep/jd-runs", manager=manager,
                           resume=r["id"], jd=jd["id"], other=alt["id"], unused=unused["id"], plan=plan_path,
                           notes=notes_path, old_db=old, sparse_db=sparse)


def _start(ctx, *, operation=None, resume=None):
    operation = operation or str(uuid4())
    response = ctx.http.post(ctx.base, json={"resume_id": resume or ctx.resume, "jd_id": ctx.jd, "operation_id": operation})
    assert response.status_code == 201, response.text
    return response.json(), operation


def _path(ctx, run):
    return f"{ctx.base}/{run['id']}"


def _advance(ctx, run, phase):
    response = ctx.http.post(_path(ctx, run) + "/steps/" + phase, json={"revision": run["revision"]})
    assert response.status_code == 200, response.text
    return response.json()


def _finish(ctx, run=None):
    run = run or _start(ctx)[0]
    for phase in ("evidence", "questions", "draft"):
        run = _advance(ctx, run, phase)
    return run


def _approve(ctx, run):
    return ctx.http.post(_path(ctx, run) + "/confirm", json={"approval": run["draft"]["approval"], "consent": True})


def _plan(ctx):
    return json.loads(ctx.plan.read_text(encoding="utf-8"))


def _has_private_text(value):
    text = json.dumps(value, ensure_ascii=False)
    return any(x in text for x in (
        "KEEP_NOTE_SENTINEL", "NOT_SELECTED_SENTINEL", "OLD_SHORT_SUMMARY_SENTINEL", "私有测试正文", "合成应聘者-测试简历", "/Users/", "/tmp/",
    ))


def test_resume_in_new_api_instance_and_duplicate_step_is_idempotent(ctx):
    first, operation = _start(ctx)
    assert first["revision"] == 0
    first_copy, _ = _start(ctx, operation=operation)
    assert first_copy["id"] == first["id"]
    assert ctx.http.post(_path(ctx, first) + "/steps/draft", json={"revision": 0}).status_code == 409
    after = _advance(ctx, first, "evidence")
    assert after["revision"] == 1 and [event["step"] for event in after["events"]] == ["evidence"]
    with ctx.new_client() as reopened:
        ctx.http = reopened
        loaded = ctx.http.get(_path(ctx, first))
        assert loaded.status_code == 200 and loaded.json()["revision"] == 1
        replay = _advance(ctx, first, "evidence")
        assert (replay["revision"], replay["events"], replay["evidence"]) == (after["revision"], after["events"], after["evidence"])
        assert ctx.http.get(_path(ctx, first) + "/citations/J1").json()["text"].startswith("熟悉 Python")
        assert ctx.http.get(_path(ctx, first) + "/citations/R1").json()["text"].startswith("Python 测试服务")
        assert ctx.http.get(_path(ctx, first) + "/citations/R6").status_code == 404
        assert ctx.http.get(_path(ctx, first).replace(_GOAL, "another_goal")).status_code == 404


def test_exact_old_snapshot_after_activation_and_retired_source_blocks_old_draft(ctx):
    run, _ = _start(ctx)
    run = _advance(ctx, run, "evidence")
    ctx.manager.activate("fixture-newer")
    for phase in ("questions", "draft"):
        run = _advance(ctx, run, phase)
    expected = {"engineering-如何比较并发-01234567", "prior-docker", "prior-react"}
    assert {q["question_id"] for q in run["questions"]["items"]} == expected
    for q in run["questions"]["items"]:
        query = parse_qs(urlparse(q["href"]).query)
        assert q["snapshot_id"] == "fixture-frozen"
        assert query == {"question_id": [q["question_id"]], "snapshot_id": ["fixture-frozen"]}
    newer, _ = _start(ctx)
    assert newer["snapshot_id"] == "fixture-newer"
    original_plan = ctx.plan.read_bytes()
    ctx.old_db.unlink()
    stale = ctx.http.get(_path(ctx, run)).json()
    assert stale["status"] == "stale"
    assert not any(stale.get(key) for key in ("evidence", "questions", "draft"))
    assert _approve(ctx, run).status_code == 409
    assert ctx.http.get(_path(ctx, run) + "/citations/J1").status_code == 409
    assert ctx.plan.read_bytes() == original_plan


@pytest.mark.parametrize("change", ["same_id_edit", "delete_reselect"])
def test_changed_attachment_never_replays_its_old_evidence_or_approval(ctx, change):
    original = _finish(ctx)
    stored = ctx.plan.read_bytes()
    current_id = ctx.resume
    if change == "same_id_edit":
        with store.connection() as db:
            db.execute("UPDATE materials SET sections=? WHERE goal_id=? AND id=?",
                       (json.dumps([{"location": "替换", "text": "Vue 合成新证据"}]), _GOAL, ctx.resume))
    else:
        assert ctx.http.delete(f"/goals/{_GOAL}/prep/materials/{ctx.resume}").status_code == 200
        current_id = store.add_material(_GOAL, "resume", "替换合成资料", "text", [
            {"location": "替换", "text": "Vue 合成新证据"},
        ])["id"]
    assert ctx.http.get(_path(ctx, original)).json()["status"] == "stale"
    assert ctx.http.get(_path(ctx, original) + "/citations/R1").status_code == 409
    assert _approve(ctx, original).status_code == 409
    assert ctx.http.post(_path(ctx, original) + "/steps/evidence", json={"revision": 0}).status_code == 409
    assert ctx.plan.read_bytes() == stored
    replacement = _advance(ctx, _start(ctx, resume=current_id)[0], "evidence")
    assert replacement["id"] != original["id"] and replacement["evidence"] != original["evidence"]
    assert "18 个测试" not in str(replacement["evidence"])


def test_unused_reference_changes_do_not_invalidate_and_missing_questions_abstain(ctx):
    ctx.manager.activate("fixture-sparse")
    run, _ = _start(ctx)
    assert ctx.http.post(ctx.base, json={
        "resume_id": ctx.unused, "jd_id": ctx.jd, "operation_id": str(uuid4()),
    }).status_code in (409, 422)
    assert ctx.http.delete(f"/goals/{_GOAL}/prep/materials/{ctx.unused}").status_code == 200
    assert ctx.http.post(ctx.base, json={
        "resume_id": ctx.other, "jd_id": ctx.jd, "operation_id": str(uuid4()),
    }).status_code in (404, 409)
    run = _advance(ctx, run, "evidence")
    run = _advance(ctx, run, "questions")
    assert run["questions"]["items"] == [] and run["questions"].get("explanation")
    assert "外部目标不应进入" not in str(run)
    assert ctx.http.get(ctx.base, headers={"Origin":"https://outside.example.org"}).status_code == 403


@pytest.mark.parametrize("lose_material", [False, True])
def test_confirm_once_after_ambiguous_receipt_write_no_plan_or_note_replacement(ctx, monkeypatch, lose_material):
    run = _finish(ctx)
    previous = _plan(ctx)
    existing_notes = ctx.notes.read_bytes()
    record = jd_runs._record

    def lost_checkpointer(db, row, stage, result):
        if stage == "confirmed":
            raise RuntimeError("synthetic crash after plan acknowledgement but before checkpoint")
        return record(db, row, stage, result)

    with monkeypatch.context() as fault:
        fault.setattr(jd_runs, "_record", lost_checkpointer)
        assert _approve(ctx, run).status_code == 500
    durable = _plan(ctx)
    assert durable["plan"][:1] == previous["plan"]
    assert len(durable["plan"]) > len(previous["plan"])
    assert durable["planChecklist"]["0"] is True
    if lose_material:
        # The write succeeded before the process died. Later source removal
        # forbids reopening extracts but must not apply the same plan twice.
        assert ctx.http.delete(f"/goals/{_GOAL}/prep/materials/{ctx.resume}").status_code == 200
    read = ctx.http.get(_path(ctx, run)).json()
    assert read.get("needs_reconcile") is True or (read["status"] == "confirmed" and read.get("receipt"))
    if lose_material:
        assert not any(read.get(key) for key in ("evidence", "questions", "draft"))
    with ctx.new_client() as reopened:
        ctx.http = reopened
        accepted = _approve(ctx, run)
        assert accepted.status_code == 200, accepted.text
        assert _approve(ctx, run).json()["receipt"] == accepted.json()["receipt"]
    assert _plan(ctx) == durable and ctx.notes.read_bytes() == existing_notes
    receipt = accepted.json()["receipt"]
    assert receipt["added"] == len(durable["plan"]) - len(previous["plan"])
    assert not _has_private_text(receipt)
    if lose_material:
        assert ctx.http.get(_path(ctx, run)+"/citations/R1").status_code == 409
        assert receipt["sources"]["materials"]["sources"]["resume"]["id"] == ctx.resume


def test_receipt_includes_only_material_versions_citation_locations_and_frozen_question_ids(ctx):
    run = _finish(ctx)
    response = _approve(ctx, run)
    assert response.status_code == 200, response.text
    body = response.json()
    receipt = body["receipt"]
    provenance = receipt.get("sources") or receipt.get("source_receipt") or body.get("source_receipt")
    assert isinstance(provenance, dict), "a confirmation needs an explicit, allow-listed source receipt"
    assert provenance["materials"]["sources"]["resume"]["id"] == ctx.resume
    assert provenance["materials"]["sources"]["jd"]["id"] == ctx.jd
    assert provenance["knowledge"]["snapshot_id"] == "fixture-frozen"
    assert set(provenance["knowledge"]["question_ids"]) == {"engineering-如何比较并发-01234567", "prior-docker", "prior-react"}
    assert not _has_private_text(provenance) and ctx.unused not in str(provenance)


def test_competing_formal_plan_change_is_not_overwritten(ctx):
    original = ctx.plan.read_bytes()
    run = _finish(ctx)
    assert ctx.plan.read_bytes() == original
    competing = _plan(ctx)
    competing["plan"].append("另一个窗口新加的实际步骤")
    file_io.save_json(competing, str(ctx.plan))
    final_before = ctx.plan.read_bytes()
    assert _approve(ctx, run).status_code == 409
    assert ctx.plan.read_bytes() == final_before
    assert _plan(ctx)["plan"][-1] == "另一个窗口新加的实际步骤"


def test_question_snapshot_replacement_while_tool_finishes_cannot_store_checkpoint(ctx, monkeypatch):
    run = _advance(ctx, _start(ctx)[0], "evidence")
    original = pack._questions

    def change_after_query(*args, **kwargs):
        result = original(*args, **kwargs)
        with closing(sqlite3.connect(ctx.old_db)) as db, db:
            db.execute("UPDATE knowledge SET question=? WHERE id=?",
                       ("替换后的合成问题", "engineering-如何比较并发-01234567"))
        return result

    monkeypatch.setattr(pack, "_questions", change_after_query)
    response = ctx.http.post(_path(ctx, run) + "/steps/questions", json={"revision": run["revision"]})
    assert response.status_code == 409, response.text
    rejected = ctx.http.get(_path(ctx, run)).json()
    assert rejected["status"] == "stale" and not rejected.get("questions")
    assert rejected["revision"] == run["revision"]
    assert all(event["step"] != "questions" for event in rejected["events"])


def test_fixture_dry_run_recalculates_without_checkpoint_or_plan_mutation(ctx):
    run, _ = _start(ctx)
    original_plan = ctx.plan.read_bytes()
    result = ctx.http.post(_path(ctx, run) + "/replay")
    assert result.status_code == 200, result.text
    result = result.json()
    assert result["dry_run"] and not result["plan_written"] and not result["checkpoint_written"]
    assert result["snapshot_id"] == "fixture-frozen" and result["matches_saved"] == {
        "evidence": None, "questions": None, "draft": None,
    }
    assert ctx.http.get(_path(ctx, run)).json()["revision"] == 0
    assert ctx.plan.read_bytes() == original_plan and not _has_private_text(result)
    complete = _finish(ctx, run)
    ctx.manager.activate("fixture-newer")
    rebuilt = ctx.http.post(_path(ctx, complete) + "/replay")
    assert rebuilt.status_code == 200, rebuilt.text
    assert rebuilt.json()["matches_saved"] == {"evidence": True, "questions": True, "draft": True}
    assert rebuilt.json()["snapshot_id"] == "fixture-frozen"
    reading = ctx.http.get(_path(ctx, complete)).json()
    assert reading["events"] == complete["events"]
    assert ctx.plan.read_bytes() == original_plan


def test_bounded_question_failure_persists_only_safe_diagnostic_and_explicit_retry_works(ctx, monkeypatch):
    run = _advance(ctx, _start(ctx)[0], "evidence")
    before_plan = ctx.plan.read_bytes()

    def provider_like_error(*args, **kwargs):
        raise pack.QuestionSearchLimit("PRIVATE low-level diagnostics /tmp/worker")

    with monkeypatch.context() as interrupted:
        interrupted.setattr(pack, "_questions", provider_like_error)
        failed = ctx.http.post(_path(ctx, run) + "/steps/questions", json={"revision": run["revision"]})
        assert failed.status_code == 503 and "PRIVATE" not in failed.text and "/tmp/" not in failed.text
    with ctx.new_client() as reopened:
        ctx.http = reopened
        saved = ctx.http.get(_path(ctx, run)).json()
        assert saved["revision"] == run["revision"] and saved["next_step"] == "questions"
        assert not saved.get("questions")
        assert len(saved["failures"]) == 1
        diagnostic = saved["failures"][0]
        assert (diagnostic["step"], diagnostic["code"], diagnostic["attempts"]) == ("questions", "budget_exceeded", 1)
        recovered = _advance(ctx, saved, "questions")
        assert recovered["revision"] == run["revision"] + 1 and recovered["questions"]["items"]
    assert ctx.plan.read_bytes() == before_plan


@pytest.fixture
def wire_choice(monkeypatch):
    """Capture the actual installed SDK wire JSON, without allowing HTTP sockets."""
    from app.prep import jd_advice

    clients = []
    def install(choice, on_call=None):
        calls = []
        def response(request):
            assert request.url.path == "/v1/chat/completions"
            payload = json.loads(request.content)
            assert "tools" not in payload and len(payload["messages"]) == 2
            assert [row["role"] for row in payload["messages"]] == ["system", "user"]
            schema = payload["response_format"]["json_schema"]["schema"]
            assert set(schema["properties"]) == {"choice"} and schema["additionalProperties"] is False
            calls.append(json.loads(payload["messages"][-1]["content"]))
            if on_call is not None:
                on_call()
            return httpx.Response(200, json={
                "id": "chatcmpl-synthetic", "object": "chat.completion", "created": 1,
                "model": "gpt-4o-mini", "choices": [{
                    "index": 0, "message": {"role": "assistant", "content": json.dumps({"choice": choice})},
                    "finish_reason": "stop",
                }], "usage": {"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13},
            })
        transport = httpx.MockTransport(response)
        connection = httpx.AsyncClient(transport=transport, trust_env=False)
        clients.append(connection)
        def sdk_model(**options):
            assert options["role"] == "router" and options["max_tokens"] == 96 and options["max_retries"] == 0
            return ChatOpenAI(model="gpt-4o-mini", api_key="synthetic-no-real-provider",
                              base_url="http://127.0.0.1:1/v1", http_async_client=connection, max_retries=0)
        monkeypatch.setattr(jd_advice, "create_chat_model", sdk_model)
        return calls
    yield install
    for client in clients:
        asyncio.run(client.aclose())


def test_optional_choice_requires_consent_and_sends_only_enumerated_counters(ctx, wire_choice):
    run = _advance(ctx, _start(ctx)[0], "evidence")
    before = ctx.plan.read_bytes()
    calls = wire_choice("ask_user")
    endpoint = _path(ctx, run) + "/choose-next"
    assert ctx.http.post(endpoint, json={"revision": run["revision"]}).status_code == 422
    assert ctx.http.post(endpoint, json={"revision": run["revision"], "consent": False}).status_code == 422
    assert ctx.http.post(endpoint, json={"revision": 0, "consent": True}).status_code == 409
    assert calls == []
    result = ctx.http.post(endpoint, json={"revision": run["revision"], "consent": True})
    assert result.status_code == 200, result.text
    reply = result.json()
    assert (reply["phase"], reply["suggestion"], reply["provider_used"], reply["executed"]) == (
        "questions", "ask_user", True, False)
    assert len(calls) == 1
    assert calls[0] == {"phase": "questions", "completed_steps": 1, "requirements_found": 1,
                        "direct_resume_evidence": 1, "original_questions": 0}
    after = ctx.http.get(_path(ctx, run)).json()
    assert after["revision"] == run["revision"] and not after.get("questions")
    assert ctx.plan.read_bytes() == before


def test_optional_continue_executes_only_current_local_step_and_replay_is_fenced(ctx, wire_choice):
    run = _advance(ctx, _start(ctx)[0], "evidence")
    notes, plan = ctx.notes.read_bytes(), ctx.plan.read_bytes()
    calls = wire_choice("continue")
    endpoint = _path(ctx, run) + "/choose-next"
    req = {"revision": run["revision"], "consent": True}
    chosen = ctx.http.post(endpoint, json=req)
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["executed"] and chosen.json()["provider_used"]
    after = ctx.http.get(_path(ctx, run)).json()
    assert after["revision"] == run["revision"] + 1
    assert [event["step"] for event in after["events"]] == ["evidence", "questions"]
    assert after["next_step"] == "draft" and not after.get("draft") and not after.get("receipt")
    duplicate = ctx.http.post(endpoint, json=req)
    assert duplicate.status_code == 409, duplicate.text
    assert len(calls) == 1 and calls[0]["phase"] == "questions"
    assert ctx.plan.read_bytes() == plan and ctx.notes.read_bytes() == notes


def test_optional_choice_rechecks_frozen_source_after_model_returns(ctx, wire_choice):
    run = _advance(ctx, _start(ctx)[0], "evidence")
    plan = ctx.plan.read_bytes()
    calls = wire_choice("continue", on_call=ctx.old_db.unlink)
    denied = ctx.http.post(_path(ctx, run) + "/choose-next", json={"revision": run["revision"], "consent": True})
    assert denied.status_code == 409 and len(calls) == 1
    rejected = ctx.http.get(_path(ctx, run)).json()
    assert rejected["status"] == "stale" and rejected["revision"] == run["revision"]
    assert not rejected.get("questions") and not rejected.get("draft")
    assert ctx.plan.read_bytes() == plan
