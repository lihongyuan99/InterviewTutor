"""Local, durable JD preparation in a small fixed sequence (no model or embeddings)."""

from contextlib import contextmanager
import hashlib
import hmac
import json
from typing import Literal
from uuid import uuid4

from app.core.task_plan import local_append
from app.knowledge.snapshot import KnowledgeSnapshot
from app.prep import pack, store

Step = Literal["evidence", "questions", "draft"]
STEPS = ("evidence", "questions", "draft")
_LIMIT = 24
_STEP_FAILURE_LIMIT = 3
_WORKFLOW_VERSION = 2


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@contextmanager
def _db():
    with store.connection() as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS jd_prep_runs (
                goal_id TEXT NOT NULL, id TEXT NOT NULL, version INTEGER NOT NULL,
                workflow_version INTEGER NOT NULL, created_at TEXT NOT NULL,
                operation_id TEXT NOT NULL, resume_id TEXT NOT NULL, jd_id TEXT NOT NULL,
                materials_revision TEXT NOT NULL, snapshot_id TEXT NOT NULL, snapshot_revision TEXT NOT NULL,
                PRIMARY KEY(goal_id, id), UNIQUE(goal_id, version), UNIQUE(goal_id, operation_id)
            );
            CREATE TABLE IF NOT EXISTS jd_prep_steps (
                goal_id TEXT NOT NULL, run_id TEXT NOT NULL, step TEXT NOT NULL,
                completed_at TEXT NOT NULL, result TEXT NOT NULL, trace TEXT,
                PRIMARY KEY(goal_id, run_id, step),
                FOREIGN KEY(goal_id,run_id) REFERENCES jd_prep_runs(goal_id,id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS jd_prep_failures (
                goal_id TEXT NOT NULL, run_id TEXT NOT NULL, step TEXT NOT NULL,
                last_at TEXT NOT NULL, code TEXT NOT NULL, attempts INTEGER NOT NULL,
                PRIMARY KEY(goal_id,run_id,step),
                FOREIGN KEY(goal_id,run_id) REFERENCES jd_prep_runs(goal_id,id) ON DELETE CASCADE
            );
        """)
        if not any(row["name"] == "trace" for row in db.execute("PRAGMA table_info(jd_prep_steps)")):
            db.execute("ALTER TABLE jd_prep_steps ADD COLUMN trace TEXT")
        yield db


def _documents(db, goal, resume, jd):
    try:
        docs = (store.material_in(db, goal, resume), store.material_in(db, goal, jd))
    except store.PrepError as exc:
        raise store.PrepError("原简历或岗位 JD 不存在。请重新选择材料后开始新版本。", 409) from exc
    if tuple(doc["kind"] for doc in docs) != ("resume", "jd"):
        raise store.PrepError("请选择一份简历和一份岗位 JD。", 422)
    return docs


def _inputs(db, run) -> tuple[tuple[dict, dict], KnowledgeSnapshot]:
    from app.prep import source_versions

    if run["workflow_version"] != _WORKFLOW_VERSION:
        raise store.PrepError("备战流程版本已更新。请使用相同材料开始一个新版本。", 409)
    docs = _documents(db, run["goal_id"], run["resume_id"], run["jd_id"])
    if not hmac.compare_digest(run["materials_revision"], source_versions.stamp_materials(docs)):
        raise store.PrepError("简历或岗位 JD 已变更。原结果已锁定，请选择材料后开始新版本。", 409)
    snapshot, revision = source_versions.get_frozen_snapshot(run["snapshot_id"])
    if not hmac.compare_digest(run["snapshot_revision"], revision):
        raise store.PrepError("固定的题库文件已改变，请重新开始；不会使用旧结果确认。", 409)
    return docs, snapshot


def _row(db, goal, key):
    found = db.execute("SELECT * FROM jd_prep_runs WHERE goal_id=? AND id=?", (goal, key)).fetchone()
    if found is None:
        raise store.PrepError("当前目标没有这个备战版本。", 404)
    return found


def _steps(db, run) -> dict:
    return {row["step"]: (json.loads(row["result"]), row["completed_at"], json.loads(row["trace"]) if row["trace"] else None)
            for row in db.execute(
        "SELECT step, result, completed_at, trace FROM jd_prep_steps WHERE goal_id=? AND run_id=?",
        (run["goal_id"], run["id"]),
    )}


def _record(db, run, step, result, trace=None):
    db.execute("INSERT INTO jd_prep_steps VALUES (?, ?, ?, ?, ?, ?)",
               (run["goal_id"], run["id"], step, store._now(), json.dumps(result, ensure_ascii=False),
                json.dumps(trace) if trace else None))


def _record_failure(db, run, step, code):
    db.execute("""
        INSERT INTO jd_prep_failures VALUES (?,?,?,?,?,1)
        ON CONFLICT(goal_id,run_id,step) DO UPDATE SET last_at=excluded.last_at,code=excluded.code,
        attempts=MIN(999,attempts+1)
    """, (run["goal_id"], run["id"], step, store._now(), code))


def _next(checkpoints: dict):
    return next((step for step in STEPS if step not in checkpoints), None)


def _summary(run, checkpoints: dict) -> dict:
    phase = _next(checkpoints)
    return {
        "id": run["id"], "version": run["version"], "workflow_version": run["workflow_version"],
        "created_at": run["created_at"], "snapshot_id": run["snapshot_id"],
        "resume_id": run["resume_id"], "jd_id": run["jd_id"], "revision": len(checkpoints),
        "next_step": phase, "status": "confirmed" if "confirmed" in checkpoints else ("draft" if phase is None else "active"),
        "events": [
            {"step": step, "at": checkpoints[step][1], "trace": checkpoints[step][2]}
            for step in (*STEPS, "confirmed") if step in checkpoints
        ],
    }


def _view(db, run) -> dict:
    checkpoints = _steps(db, run)
    public = _summary(run, checkpoints)
    public["failures"] = [dict(row) for row in db.execute(
        "SELECT step,last_at,code,attempts FROM jd_prep_failures WHERE goal_id=? AND run_id=? ORDER BY last_at",
        (run["goal_id"], run["id"]),
    )]
    try:
        docs, _ = _inputs(db, run)
    except store.PrepError as exc:
        if public["status"] != "confirmed":
            public["status"] = "stale"
        return {**public, "blocked_reason": str(exc), "receipt": checkpoints.get("confirmed", (None,))[0]}
    draft = checkpoints.get("draft", (None,))[0]
    if draft is not None and public["status"] == "draft":
        # If the plan append completed before the SQLite acknowledgement,
        # resume should offer a safe retry rather than report it as stale.
        try:
            current, _ = _plan_call(local_append.baseline, run["goal_id"])
            if current != draft["base"]:
                public["blocked_reason"] = "正式计划或另一份草案已改变。请重新开始，本次不会覆盖。"
        except store.PrepError as exc:
            public["blocked_reason"] = str(exc)
    return {
        **public, "sources": {"resume": docs[0]["name"], "jd": docs[1]["name"]},
        "evidence": checkpoints.get("evidence", (None,))[0],
        "questions": checkpoints.get("questions", (None,))[0],
        "draft": ({k: v for k, v in draft.items() if k != "base"} if draft else None),
        "receipt": checkpoints.get("confirmed", (None,))[0],
    }


def list_runs(goal: str) -> list[dict]:
    """Mark definitely invalid pending runs without material excerpts in list reads."""
    from app.prep import source_versions

    with _db() as db:
        material_keys = {(row["id"], row["kind"]) for row in db.execute(
            "SELECT id, kind FROM materials WHERE goal_id=?", (goal,),
        )}
        pinned: dict[str, str | None] = {}
        output = []
        for run in db.execute("SELECT * FROM jd_prep_runs WHERE goal_id=? ORDER BY version DESC LIMIT ?", (goal, _LIMIT)):
            row = _summary(run, _steps(db, run))
            if row["status"] != "confirmed":
                available = (run["workflow_version"] == _WORKFLOW_VERSION
                             and (run["resume_id"], "resume") in material_keys and (run["jd_id"], "jd") in material_keys)
                if available:
                    key = run["snapshot_id"]
                    if key not in pinned:
                        try:
                            pinned[key] = source_versions.get_frozen_snapshot(key)[1]
                        except store.PrepError:
                            pinned[key] = None
                    available = pinned[key] == run["snapshot_revision"]
                if not available:
                    row["status"] = "stale"
            output.append(row)
        return output


def start(goal: str, resume: str, jd: str, operation: str) -> dict:
    from app.prep import source_versions

    with _db() as db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute("SELECT * FROM jd_prep_runs WHERE goal_id=? AND operation_id=?", (goal, operation)).fetchone()
        if old:
            if (old["resume_id"], old["jd_id"]) != (resume, jd):
                raise store.PrepError("这次开始请求的材料已改变，请重新选择后新建版本。", 409)
            return _view(db, old)
        docs = _documents(db, goal, resume, jd)
        snap, checksum = source_versions.get_frozen_snapshot()
        version = db.execute("SELECT COALESCE(MAX(version),0) FROM jd_prep_runs WHERE goal_id=?", (goal,)).fetchone()[0] + 1
        if version > _LIMIT:
            raise store.PrepError("这个目标的备战版本已达上限。", 409)
        key = uuid4().hex
        db.execute("INSERT INTO jd_prep_runs VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   (goal, key, version, _WORKFLOW_VERSION, store._now(), operation, resume, jd,
                    source_versions.stamp_materials(docs), snap.snapshot_id, checksum))
        return _view(db, _row(db, goal, key))


def read(goal: str, key: str) -> dict:
    with _db() as db:
        db.execute("BEGIN IMMEDIATE")
        run = _row(db, goal, key)
        _recover(db, run, _steps(db, run))
        return _view(db, run)


def advice_metadata(goal: str, key: str, revision: int):
    from app.prep.jd_advice import AdviceMetadata

    with _db() as db:
        db.execute("BEGIN")
        run = _row(db, goal, key)
        _inputs(db, run)
        checkpoints = _steps(db, run)
        phase = _next(checkpoints)
        if phase is None or revision != len(checkpoints):
            raise store.PrepError("没有可建议的下一步，或备战版本已更新。请先刷新。", 409)
        evidence = checkpoints.get("evidence", ([],))[0]
        questions = checkpoints.get("questions", ({"items": []},))[0]["items"]
        return AdviceMetadata(
            phase=phase, completed_steps=len(checkpoints), requirements_found=len(evidence),
            direct_resume_evidence=sum(row["evidence"] is not None for row in evidence),
            original_questions=len(questions),
        )


def _plan_call(func, *args):
    try:
        return func(*args)
    except local_append.PlanConflict as exc:
        raise store.PrepError(str(exc), 409) from exc


def _draft(goal: str, run, checkpoints: dict) -> dict:
    base, existing = _plan_call(local_append.baseline, goal)
    evidence, questions = checkpoints["evidence"][0], checkpoints["questions"][0]["items"]
    suggestions = pack.local_actions(evidence)[:2]
    candidates = [
        *({"text": item["text"], "refs": item["refs"]} for item in suggestions),
        *({"text": "练习原题：" + item["question"][:180], "refs": [], "question_id": item["question_id"]}
          for item in questions),
    ]
    found = {step.strip() for step in existing}
    additions = []
    for item in candidates:
        if item["text"] not in found:
            additions.append(item)
            found.add(item["text"])
    draft = {"base": base, "additions": additions, "existing_count": sum(bool(step.strip()) for step in existing)}
    draft["approval"] = _approval(run, draft)
    return draft


def _approval(run, draft) -> str:
    return _digest(["jd-prep-confirm-v1", run["goal_id"], run["id"], run["materials_revision"],
                    run["snapshot_revision"], draft["base"], draft["additions"], draft["existing_count"]])


def _recover(db, run, checkpoints):
    draft = checkpoints.get("draft", (None,))[0]
    if not draft or "confirmed" in checkpoints:
        return None
    approval = _approval(run, draft)
    receipt = _plan_call(local_append.receipt, run["goal_id"], run["id"], approval)
    if receipt is not None:
        _record_confirmation(db, run, checkpoints, receipt)
    return receipt


def _record_confirmation(db, run, checkpoints, receipt):
    from app.prep.source_versions import source_receipt

    attribution = source_receipt(run, checkpoints["evidence"][0], checkpoints["questions"][0])
    _record(db, run, "confirmed", {**receipt, "sources": attribution})


def _execute(run, phase, checkpoints, docs, snapshot, *, selector=None):
    from app.prep import jd_tools

    scope = jd_tools.Scope(goal_id=run["goal_id"], resume_id=run["resume_id"],
                           jd_id=run["jd_id"], snapshot_id=run["snapshot_id"])
    return jd_tools.execute(
        scope=scope, phase=phase, checkpoints={k: v[0] for k, v in checkpoints.items()}, documents=docs,
        snapshot=snapshot, build_draft=lambda ev, qs: _draft(
            run["goal_id"], run, {"evidence": (ev,), "questions": (qs,)},
        ),
        selector=selector,
    )


def advance(goal: str, key: str, revision: int, phase: Step, *, selector=None,
            selected_by: Literal["user", "model", "local_fallback"] = "user") -> dict:
    from app.prep import jd_tools

    failure = None
    with _db() as db:
        db.execute("BEGIN IMMEDIATE")
        run = _row(db, goal, key)
        docs, snapshot = _inputs(db, run)
        checkpoints = _steps(db, run)
        if phase in checkpoints:
            return _view(db, run)
        if revision != len(checkpoints) or phase != _next(checkpoints):
            raise store.PrepError("备战进度已变化。请先重新读取这个版本。", 409)
        failures = db.execute(
            "SELECT attempts FROM jd_prep_failures WHERE goal_id=? AND run_id=? AND step=?", (goal, key, phase),
        ).fetchone()
        if failures and failures["attempts"] >= _STEP_FAILURE_LIMIT:
            raise store.PrepError("此步骤已达重试上限。检查材料或题库后开始新版本。", 409)
        try:
            outcome = _execute(run, phase, checkpoints, docs, snapshot, selector=selector)
        except jd_tools.ToolFailure as exc:
            _inputs(db, run)
            if exc.code != "needs_user":
                _record_failure(db, run, phase, exc.code)
            failure = exc
        else:
            _inputs(db, run)
            _record(db, run, phase, outcome.result, {**outcome.event.model_dump(mode="json"), "selected_by": selected_by})
            return _view(db, run)
    raise failure


def confirm(goal: str, key: str, approval: str) -> dict:
    with _db() as db:
        db.execute("BEGIN IMMEDIATE")
        run = _row(db, goal, key)
        checkpoints = _steps(db, run)
        draft = checkpoints.get("draft", (None,))[0]
        if not draft or not hmac.compare_digest(_approval(run, draft), approval):
            raise store.PrepError("草案未确认或已变化，正式计划未改动。", 409)
        if "confirmed" in checkpoints:
            return _view(db, run)
        # The plan file includes an atomic receipt keyed to this exact run and
        # approval, so restarting between the plan write and this transaction
        # cannot apply again even if plan/materials subsequently changed.
        if _recover(db, run, checkpoints) is not None:
            return _view(db, run)
        _inputs(db, run)
        commit = _plan_call(
            local_append.append_once, goal, key, approval, draft["base"],
            [item["text"] for item in draft["additions"]],
        )
        _record_confirmation(db, run, checkpoints, commit)
        return _view(db, run)


def citation(goal: str, key: str, reference: str) -> dict:
    with _db() as db:
        db.execute("BEGIN")
        run = _row(db, goal, key)
        docs, _ = _inputs(db, run)
        evidence = _steps(db, run).get("evidence", ([],))[0]
        for row in evidence:
            if row["id"] == reference:
                doc, excerpt = docs[1], row["requirement"]
            elif row["evidence"] and row["evidence"]["id"] == reference:
                doc, excerpt = docs[0], row["evidence"]
            else:
                continue
            section = doc["sections"][excerpt["section_index"]]
            original = pack._source_span(section["text"], excerpt["chunk_index"], excerpt.get("end_chunk_index"))
            return {"ref": reference, "kind": doc["kind"], "name": doc["name"], "location": section["location"],
                    "text": original.strip()}
    raise store.PrepError("本轮没有这条证据。", 404)


def replay(goal: str, key: str) -> dict:
    """Fresh local recomputation; don't reuse outputs, write checkpoints, or commit plan."""
    with _db() as db:
        db.execute("BEGIN")
        run = _row(db, goal, key)
        docs, snapshot = _inputs(db, run)
        saved = _steps(db, run)
        fresh, traces, matches = {}, [], {}
        for step in STEPS:
            outcome = _execute(run, step, fresh, docs, snapshot)
            fresh[step] = (outcome.result,)
            traces.append(outcome.event.model_dump(mode="json"))
            matches[step] = (saved[step][0] == outcome.result) if step in saved else None
        _inputs(db, run)
        return {"run_id": key, "snapshot_id": snapshot.snapshot_id, "dry_run": True,
                "plan_written": False, "checkpoint_written": False, "matches_saved": matches, "trace": traces}
