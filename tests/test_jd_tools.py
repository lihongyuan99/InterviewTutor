"""Bounded JD tools use only synthetic materials and an isolated SQLite bank."""

from copy import deepcopy
from pathlib import Path
import sqlite3
from threading import Event
import time
from urllib.parse import parse_qs, urlparse

import pytest

from app.knowledge.snapshot import KnowledgeSnapshot
from app.prep import jd_tools as tools, pack


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    def no_provider(*_):
        pytest.fail("An offline step must not call an enrichment model")

    monkeypatch.setattr(pack, "model_actions", no_provider)
    scope = tools.Scope(goal_id="practice_goal", resume_id="a" * 32, jd_id="b" * 32, snapshot_id="fixture-A")
    docs = (
        {"id": scope.resume_id, "kind": "resume", "name": "example-private-file.md",
         "sections": [{"location": "合成案例", "text": "Python 指标例子 18 项。邮箱：candidate@example.test"}]},
        {"id": scope.jd_id, "kind": "jd", "name": "never-send-this-name",
         "sections": [{"location": "合成 JD", "text": "熟悉 Python。掌握 Docker。熟悉 React。"}]},
    )
    db_path = tmp_path / "bank.db"
    with sqlite3.connect(db_path) as db:
        db.execute("CREATE TABLE knowledge (id TEXT PRIMARY KEY, question TEXT, dimension TEXT, tags TEXT, source_file TEXT)")
        db.executemany("INSERT INTO knowledge VALUES (?,?,?,?,?)", [
            ("q-python", "Python 并发的取舍是什么？", "engineering", '["Python"]', "eng.md"),
            ("q-docker", "Docker 镜像如何尽快回滚？", "deployment", '["Docker"]', "infra.md"),
            ("q-react", "React 状态更新有什么边界？", "engineering", '["React"]', "web.md"),
            ("q-irrelevant", "怎样衡量 SQL 索引选型？", "engineering", '["SQL"]', "db.md"),
        ])
    snap = KnowledgeSnapshot(scope.snapshot_id, db_path, tmp_path, {})
    return scope, docs, snap


def _draft(evidence, questions):
    actions = pack.local_actions(evidence)[:2]
    return {"base": "a" * 64, "approval": "b" * 64, "existing_count": 1, "additions": [
        *actions,
        *({"text": "练习原题：" + row["question"][:180], "refs": [], "question_id": row["question_id"]}
          for row in questions["items"]),
    ]}


def _run(env, phase, checkpoints=None, **overrides):
    scope, docs, snapshot = env
    return tools.execute(**{
        "scope": scope, "phase": phase, "checkpoints": checkpoints or {},
        "documents": docs, "snapshot": snapshot, "build_draft": _draft,
        **overrides,
    })


def test_offline_pipeline_exact_questions_and_redacted_trace(workspace):
    ev = _run(workspace, "evidence")
    assert ev.event.model_dump() == {
        "step": "evidence", "tool": "selected_material_evidence", "status": "partial",
        "count": 3, "attempts": 1, "strategy": "offline",
    }
    assert [row["id"] for row in ev.result] == ["J1", "J2", "J3"]
    assert [row["evidence"] is not None for row in ev.result] == [True, False, False]
    assert "candidate@example.test" not in str(ev.result)
    questions = _run(workspace, "questions", {"evidence": ev.result})
    assert questions.event.status == "ok"
    ids = [item["question_id"] for item in questions.result["items"]]
    assert ids == ["q-python", "q-docker", "q-react"]
    for item in questions.result["items"]:
        url = urlparse(item["href"])
        assert url.path == "/goals/practice_goal/practice"
        assert parse_qs(url.query) == {"question_id": [item["question_id"]], "snapshot_id": ["fixture-A"]}
    draft = _run(workspace, "draft", {"evidence": ev.result, "questions": questions.result})
    assert len(draft.result["additions"]) == 5
    assert draft.event.count == 5
    assert "question_id" not in draft.result["additions"][0]
    assert "q-python" not in draft.event.model_dump_json()
    assert not {"goal_id", "id", "question", "sources", "refs"} & set(draft.event.model_dump())


@pytest.mark.parametrize("phase, checkpoints", [("draft", {}), ("questions", {}), ("evidence", {"evidence": []}),
                                                ("confirm", {}), ("web_search", {})])
def test_never_dispatches_unapproved_or_out_of_order_capabilities(workspace, phase, checkpoints):
    with pytest.raises(tools.ToolFailure) as error:
        _run(workspace, phase, checkpoints, build_draft=lambda *_: pytest.fail("unexpected draft"))
    assert error.value.code == "ineligible_step"


def test_scope_and_evidence_must_match_original_material(workspace):
    scope, docs, snap = workspace
    cases = [
        {"documents": docs[::-1]},
        {"documents": ({**docs[0], "id": "c" * 32}, docs[1])},
        {"snapshot": KnowledgeSnapshot("fixture-B", snap.db_path, snap.source_dir, {})},
    ]
    for override in cases:
        with pytest.raises(tools.ToolFailure, match="不一致") as error:
            _run(workspace, "evidence", **override)
        assert error.value.code == "invalid_scope"
    result = _run(workspace, "evidence").result
    data = deepcopy(result)
    data[0]["requirement"]["text"] = "NOT IN SOURCE"
    with pytest.raises(tools.ToolFailure) as error:
        _run(workspace, "questions", {"evidence": data})
    assert error.value.code == "invalid_result"


@pytest.mark.parametrize("modifier", [
    {"href": "/goals/another/practice?question_id=q-python&snapshot_id=fixture-A"},
    {"question": "A question absent from the selected snapshot"},
    {"source_file": "different.md"},
    {"snapshot_id": "fixture-old"},
])
def test_question_results_need_exact_goal_snapshot_original(workspace, modifier):
    ev = _run(workspace, "evidence").result
    questions = _run(workspace, "questions", {"evidence": ev}).result
    questions["items"][0].update(modifier)
    with pytest.raises(tools.ToolFailure) as error:
        _run(workspace, "draft", {"evidence": ev, "questions": questions},
             build_draft=lambda *_: pytest.fail("unchecked question reached the draft"))
    assert error.value.code == "invalid_result"


def test_draft_tool_cannot_invent_refs_or_plan_edits(workspace):
    ev = _run(workspace, "evidence").result
    questions = _run(workspace, "questions", {"evidence": ev}).result

    def injected(*args):
        return {**_draft(*args), "additions": [{"text": "编造证据", "refs": ["J1", "R6"]}]}

    def overwrite(*args):
        return {**_draft(*args), "replace_plan": True}

    for build in (injected, overwrite):
        with pytest.raises(tools.ToolFailure) as error:
            _run(workspace, "draft", {"evidence": ev, "questions": questions}, build_draft=build)
        assert error.value.code == "invalid_result"


def test_no_match_abstains_instead_of_padding_with_fake_or_generic_question(workspace):
    scope, docs, snap = workspace
    with sqlite3.connect(snap.db_path) as db:
        db.execute("DELETE FROM knowledge WHERE id!='q-irrelevant'")
    ev = _run(workspace, "evidence")
    original = _run(workspace, "questions", {"evidence": ev.result})
    assert original.event.status == "abstained"
    assert original.result["items"] == [] and "未补写" in original.result["explanation"]
    partial = _run(workspace, "draft", {"evidence": ev.result, "questions": original.result})
    assert partial.event.status == "partial"
    assert all("question_id" not in item for item in partial.result["additions"])


def test_strategy_sees_metadata_only_and_can_stop_before_bank_lookup(workspace, monkeypatch):
    scope, docs, snap = workspace
    no_direct = ({**docs[0], "sections": [{"location": "private", "text": "与职位无关的合成来信"}]}, docs[1])
    env = scope, no_direct, snap
    ev = _run(env, "evidence")
    assert ev.event.status == "partial"
    seen = []

    def stop(meta):
        seen.append(meta.model_dump(mode="json"))
        return {"action": "ask_user"}

    original = pack._questions
    monkeypatch.setattr(pack, "_questions", lambda *_a, **_k: pytest.fail("ask_user must pause before searching"))
    with pytest.raises(tools.ToolFailure) as error:
        _run(env, "questions", {"evidence": ev.result}, selector=stop)
    assert error.value.code == "needs_user"
    assert seen == [{"phase": "questions", "allowed": ["continue_partial", "ask_user"],
                     "requirement_count": 3, "matched_count": 0, "topic_count": 3}]
    monkeypatch.setattr(pack, "_questions", original)
    for response, expected in [
        ({"action": "continue_partial"}, "continue_partial"),
        ({"action": "web_search"}, "selector_fallback"),
        ({"action": "ask_user", "doc": "secret"}, "selector_fallback"),
        ("ask_user", "selector_fallback"),
    ]:
        step = _run(env, "questions", {"evidence": ev.result}, selector=lambda _: response)
        assert step.event.strategy == expected and step.event.status == "partial"
        assert step.event.count == 3 and "不代表" in step.result["explanation"]


def test_selector_timeout_has_no_retry_or_extra_queued_calls(workspace, monkeypatch):
    scope, docs, snap = workspace
    env = scope, ({**docs[0], "sections": [{"location": "private", "text": "合成来信和口头反馈"}]}, docs[1]), snap
    ev = _run(env, "evidence")
    monkeypatch.setattr(tools, "_SELECTOR_SECONDS", 0.02)
    release, finished = Event(), Event()
    attempts = []

    def slow(meta):
        attempts.append(meta)
        release.wait(3)
        finished.set()
        return {"action": "ask_user"}

    try:
        before = time.monotonic()
        q1 = _run(env, "questions", {"evidence": ev.result}, selector=slow)
        q2 = _run(env, "questions", {"evidence": ev.result}, selector=slow)
        assert time.monotonic() - before < 1
        assert q1.event.strategy == q2.event.strategy == "selector_fallback"
        assert len(attempts) == 1
    finally:
        release.set()
        assert finished.wait(1)


def test_tools_budget_rejects_large_inputs_outputs_and_elapsed(workspace, monkeypatch):
    scope, docs, snap = workspace
    huge = ({**docs[0], "sections": [{"location": "合成", "text": "x" * 64_001}]}, docs[1])
    with pytest.raises(tools.ToolFailure) as ex:
        _run(workspace, "evidence", documents=huge)
    assert ex.value.code == "budget_exceeded"
    monkeypatch.setattr(tools, "_MAX_OUTPUT", 10)
    with pytest.raises(tools.ToolFailure) as ex:
        _run(workspace, "evidence")
    assert ex.value.code == "budget_exceeded"
    monkeypatch.setattr(tools, "_Budget", lambda: type("Expired", (), {
        "check": lambda _: (_ for _ in ()).throw(tools.ToolFailure("budget_exceeded"))})())
    with pytest.raises(tools.ToolFailure) as ex:
        _run(workspace, "evidence")
    assert ex.value.code == "budget_exceeded"


def test_sqlite_immutable_read_never_includes_unpinned_wal_rows(workspace):
    scope, docs, snap = workspace
    with sqlite3.connect(snap.db_path) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("INSERT INTO knowledge VALUES ('from-sidecar','Python 假问题', 'bad', '[\"Python\"]', 'secret.md')")
        db.commit()
        assert Path(str(snap.db_path) + "-wal").exists()
        with pack._bounded_question_db(snap, lambda: None) as frozen:
            assert frozen.execute("SELECT id FROM knowledge WHERE id='from-sidecar'").fetchone() is None


def test_genuinely_unreadable_frozen_bank_returns_clipped_failure(workspace):
    scope, docs, snap = workspace
    ev = _run(workspace, "evidence")
    snap.db_path.unlink()
    with pytest.raises(tools.ToolFailure) as ex:
        _run(workspace, "questions", {"evidence": ev.result})
    assert ex.value.code == "bank_unavailable"
    assert str(snap.db_path) not in str(ex.value)


def test_unknown_requirement_is_typed_not_fabricated(workspace):
    scope, docs, snap = workspace
    docs = docs[0], {**docs[1], "sections": [{"location": "合成", "text": "我们以产品质量而骄傲"}]}
    with pytest.raises(tools.ToolFailure) as ex:
        _run(workspace, "evidence", documents=docs)
    assert ex.value.code == "no_requirements"



def test_frozen_question_limit_refuses_incomplete_scan_and_accepts_real_chinese_ids(workspace):
    _, _, snap = workspace
    ev = _run(workspace, "evidence")
    with sqlite3.connect(snap.db_path) as db:
        db.execute("UPDATE knowledge SET id='engineering-python-并发队列-bafa6141' WHERE id='q-python'")
    q = _run(workspace, "questions", {"evidence": ev.result})
    assert q.result["items"][0]["question_id"] == "engineering-python-并发队列-bafa6141"
    assert parse_qs(urlparse(q.result["items"][0]["href"]).query)["question_id"] == [
        "engineering-python-并发队列-bafa6141",
    ]
    with sqlite3.connect(snap.db_path) as db:
        db.executemany("INSERT INTO knowledge VALUES (?,?,?,?,?)",
                       ((f"other-{i}", "unknown", "generic", "[]", "file.md") for i in range(4093)))
    with pytest.raises(tools.ToolFailure) as err:
        _run(workspace, "questions", {"evidence": ev.result})
    assert err.value.code == "budget_exceeded"
