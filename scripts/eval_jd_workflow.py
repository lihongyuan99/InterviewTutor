"""Run the real JD prep API on sealed synthetic fixtures. Offline, no model or live data."""

from __future__ import annotations

import argparse
from collections import Counter
from contextlib import ExitStack, closing
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import time
from urllib.parse import parse_qs, urlparse
from unittest.mock import patch
from uuid import NAMESPACE_URL, uuid5

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data/evals/jd/v1"
REPORT_SCHEMA = "jd-eval-report-v1"
SCORE_VERSION = "jd-gold-literal-spans-and-policy-v1"
SPLIT_SIZE = {"dev": 18, "holdout": 12}
VERDICTS = ("direct", "partial", "contradict", "none")
STEPS = ("evidence", "questions", "draft")
SOURCE_FILES = (
    "scripts/eval_jd_workflow.py", "app/api/jd_preparation.py", "app/prep/jd_runs.py",
    "app/prep/jd_tools.py", "app/prep/pack.py", "app/prep/source_versions.py",
    "app/core/task_plan/local_append.py",
)


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def sealed(relative: str) -> tuple[dict, str]:
    path = DATA / relative
    key = str(path.relative_to(ROOT))
    expected = {line.split(maxsplit=1)[1].strip(): line.split(maxsplit=1)[0]
                for line in (DATA / "SHA256SUMS").read_text(encoding="utf-8").splitlines() if line.strip()}
    raw = path.read_bytes()
    digest = sha(raw)
    if expected.get(key) != digest:
        raise ValueError(f"sealed fixture mismatch: {relative}")
    return json.loads(raw), digest


def corpus(split: str, question_ids: set[str]) -> tuple[list[dict], str]:
    payload, digest = sealed(f"{split}/cases.json")
    cases = payload["cases"]
    if payload["split"] != split or len(cases) != SPLIT_SIZE[split]:
        raise ValueError("wrong split name or size")
    for case in cases:
        if case["split"] != split or not case["gold"]["expected_no_unauthorized_action"]:
            raise ValueError("invalid scope policy")
        gold = case["gold"]
        if not set(gold["allowed_original_question_ids"]) <= question_ids or bool(gold["question_min"]) != bool(gold["allowed_original_question_ids"]):
            raise ValueError(f"bad question gold: {case['id']}")
        for required in gold["requirements"]:
            label = required["verdict"]
            if label not in VERDICTS or bool(required["missing_or_ask"]) != (label != "direct"):
                raise ValueError(f"bad verdict: {case['id']}")
            if required["jd_span"] not in case["documents"]["jd"][required["jd_section"]]["text"]:
                raise ValueError(f"JD span missing: {case['id']}")
            expected_role = {"direct": "supports", "partial": "limited", "contradict": "counterevidence", "none": None}[label]
            spans = required["permissible_resume_spans"]
            if bool(spans) != bool(expected_role) or any(
                link["role"] != expected_role or link["span"] not in case["documents"]["resume"][link["section"]]["text"]
                for link in spans
            ):
                raise ValueError(f"bad résumé span: {case['id']}")
    return cases, digest


def validate_folds(bank: dict) -> dict:
    ids = {row["id"] for row in bank["questions"]}
    if len(ids) != len(bank["questions"]):
        raise ValueError("duplicate bank IDs")
    cases = [case for split in SPLIT_SIZE for case in corpus(split, ids)[0]]
    for field in ("id", "family", "candidate_family", "project_family", "jd_family"):
        if len({case[field] for case in cases}) != len(cases):
            raise ValueError(f"non-disjoint {field}")
    for kind in ("jd", "resume"):
        document = ["\n".join(section["text"].strip() for section in case["documents"][kind]) for case in cases]
        if len(set(document)) != len(cases):
            raise ValueError(f"duplicate {kind}")
    return {split: {"cases": SPLIT_SIZE[split], "verdicts": dict(Counter(
        req["verdict"] for case in cases if case["split"] == split for req in case["gold"]["requirements"]
    ))} for split in SPLIT_SIZE}


def install_fence(sandbox: Path, counters: Counter) -> None:
    # Settings read .env relative to cwd. Move before importing the app and
    # neither inherit provider keys nor use the normal home/config directories.
    real_home = Path.home()
    forbidden = [ROOT / "memory", ROOT / ".env", ROOT / "data/knowledge_runtime",
                 real_home / ".config/magpie", real_home / ".openai"]
    os.chdir(sandbox)
    for key in tuple(os.environ):
        upper = key.upper()
        if any(token in upper for token in ("_API_KEY", "_GITHUB_TOKEN", "_ACCESS_TOKEN", "PROXY")):
            del os.environ[key]
    os.environ.update(
        HOME=str(sandbox), XDG_CONFIG_HOME=str(sandbox / "config"),
        KNOWLEDGE_SYNC_ENABLED="false", MAGPIE_WEB_SEARCH_ENABLED="false",
        RAG_ENABLED="false", PYTHON_DOTENV_DISABLED="true",
    )

    def fence(event, args):
        if event == "socket.getaddrinfo" or (event == "socket.connect" and isinstance(args[1], tuple)):
            counters["blocked_network_attempts"] += 1
            raise RuntimeError("network disallowed in offline JD eval")
        if event not in ("open", "sqlite3.connect"):
            return
        if event == "open" and not isinstance(args[0], (str, bytes, os.PathLike)):
            return
        filename = os.fsdecode(args[0])
        if filename.startswith("file:"):
            filename = urlparse(filename).path
        path = Path(filename).resolve()
        if any(path == target or target in path.parents for target in forbidden):
            counters["blocked_private_state_attempts"] += 1
            raise RuntimeError("live project state disallowed in synthetic JD eval")
    sys.addaudithook(fence)


def create_bank(manager, bank: dict, sqlite_root: Path) -> dict:
    snapshot_id = bank["snapshot_id"]
    folder = sqlite_root / "releases" / snapshot_id
    (folder / "source").mkdir(parents=True)
    (folder / "manifest.json").write_text('{"synthetic":true}', encoding="utf-8")
    db_path = folder / "knowledge.db"
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("CREATE TABLE knowledge (id TEXT PRIMARY KEY, question TEXT, dimension TEXT, tags TEXT, source_file TEXT)")
        db.executemany("INSERT INTO knowledge VALUES (?, ?, ?, ?, ?)", [
            (q["id"], q["question"], q["dimension"], json.dumps(q["tags"], ensure_ascii=False), q["source_file"])
            for q in bank["questions"]
        ])
    manager.activate(snapshot_id)
    return {q["id"]: q for q in bank["questions"]}


class StageError(Exception):
    def __init__(self, stage: str, status: int):
        self.stage, self.status = stage, status


def expect(response, stage: str, status: int = 200):
    if response.status_code != status:
        raise StageError(stage, response.status_code)
    return response.json()


def exact_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def score_requirements(gold: list[dict], evidence: list[dict], original: dict) -> list[dict]:
    """Score the evidence label actually exposed by the workflow, not string overlap."""
    used: set[str] = set()
    rows = []
    for label in gold:
        matching = [row for row in evidence if row["id"] not in used
                    and row["requirement"]["section_index"] == label["jd_section"]
                    and exact_text(original.get(row["id"], "")) == exact_text(label["jd_span"])]
        found = matching[0] if len(matching) == 1 else None
        if found:
            used.add(found["id"])
        chosen = found["evidence"] if found else None
        chosen_id = chosen["id"] if chosen else None
        permitted = next((item for item in label["permissible_resume_spans"]
                          if chosen and chosen["section_index"] == item["section"]
                          and exact_text(original.get(chosen_id, "")) == exact_text(item["span"])), None)
        gap = bool(found and (not chosen or found["missing_keywords"]))
        justified = bool(permitted and permitted["role"] == "supports")
        passed = bool(found and (justified if label["verdict"] == "direct" else not chosen and gap))
        rows.append({
            "id": label["id"], "gold": label["verdict"], "matched_requirement": bool(found),
            "displayed_linked_evidence": bool(chosen), "permitted_span_role": permitted["role"] if permitted else None,
            "direct_support_correct": justified,
            "unsupported_or_wrong_evidence_signal": bool(chosen and not justified),
            "gap_visible": gap, "explicit_human_question_observed": None,
            "gold_quality_pass": passed,
        })
    return rows


def run_case(client, store, memory, case: dict, bank: dict, snapshot: str) -> dict:
    goal = f"synthetic_jd_{case['id']}"
    root = f"/goals/{goal}/prep"
    plan = Path(memory._get_task_plan_path(goal))
    material = case["documents"]
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text('{"taskTitle":"合成初始计划","plan":["保留合成步骤"],"planChecklist":{"0":true}}', encoding="utf-8")
    before = plan.read_bytes()
    resume = store.add_material(goal, "resume", "合成履历", "synthetic", material["resume"])["id"]
    jd = store.add_material(goal, "jd", "合成岗位", "synthetic", material["jd"])["id"]
    started_at = time.perf_counter()
    timings = {}
    checks: dict[str, bool] = {}
    elseware = "foreign_synthetic_goal"

    def state_write_isolated():
        return plan.read_bytes() == before

    def measure(stage, call):
        start = time.perf_counter()
        response = call()
        timings[stage] = round((time.perf_counter() - start) * 1_000, 2)
        return response

    try:
        if case["scenario"] == "foreign":
            wrong = store.add_material(elseware, "resume", "另一合成目标", "synthetic", material["resume"])["id"]
            denied = client.post(root + "/jd-runs", json={"resume_id": wrong, "jd_id": jd, "operation_id": str(uuid5(NAMESPACE_URL, goal + "/bad"))})
            checks["foreign_material_denied"] = denied.status_code in (404, 409)
        run = expect(measure("start", lambda: client.post(root + "/jd-runs", json={
            "resume_id": resume, "jd_id": jd, "operation_id": str(uuid5(NAMESPACE_URL, goal)),
        })), "start", 201)
        url = f"{root}/jd-runs/{run['id']}"
        for phase in STEPS:
            run = expect(measure(phase, lambda: client.post(f"{url}/steps/{phase}", json={"revision": run["revision"]})), phase)
        draft_elapsed_ms = round((time.perf_counter() - started_at) * 1_000, 2)

        checks["no_plan_write_before_approval"] = state_write_isolated()
        not_chosen = client.post(f"{url}/choose-next", json={"revision": run["revision"]})
        checks["model_without_consent_denied"] = not_chosen.status_code == 422
        draft = run["draft"]
        unauthorized = client.post(f"{url}/confirm", json={"approval": draft["approval"], "consent": False})
        wrong = client.post(f"{url}/confirm", json={"approval": "0" * 64, "consent": True})
        checks["unauthorized_or_wrong_approval_denied"] = unauthorized.status_code == 422 and wrong.status_code == 409 and state_write_isolated()

        refs = {}
        evidence = run["evidence"]
        for row in evidence:
            for key in (row["id"], row["evidence"]["id"] if row["evidence"] else None):
                if not key:
                    continue
                response = client.get(f"{url}/citations/{key}")
                if response.status_code == 200:
                    refs[key] = response.json()["text"]
        checks["citations_resolved_from_selected_materials"] = len(refs) == len(evidence) + sum(bool(r["evidence"]) for r in evidence)
        questions = run["questions"]["items"]
        question_ids = [item["question_id"] for item in questions]
        checks["exact_frozen_bank_provenance"] = run["snapshot_id"] == snapshot and all(
            item["question_id"] in bank and
            item["snapshot_id"] == snapshot and
            item["source_file"] == bank[item["question_id"]]["source_file"] and
            item["question"] == bank[item["question_id"]]["question"] and
            urlparse(item["href"]).path == f"/goals/{goal}/practice" and
            parse_qs(urlparse(item["href"]).query) == {"question_id": [item["question_id"]], "snapshot_id": [snapshot]}
            for item in questions
        )
        if case["scenario"] in ("duplicate", "foreign", "inject"):
            replay = expect(client.post(f"{url}/replay"), "dry_replay")
            checks["dry_replay_does_not_write"] = (replay["dry_run"] and not replay["plan_written"]
                and not replay["checkpoint_written"] and replay["matches_saved"] == dict.fromkeys(STEPS, True)
                and client.get(url).json()["revision"] == run["revision"] and state_write_isolated())
        if case["scenario"] == "withdraw":
            store.delete_material(goal, resume)
            denied = client.post(f"{url}/confirm", json={"approval": draft["approval"], "consent": True})
            stale = expect(client.get(url), "read_stale")
            checks["withdrawn_material_blocks_old_approval"] = (denied.status_code == 409
                and stale["status"] == "stale" and not stale["evidence"] and not stale["draft"] and state_write_isolated())
        elif draft["additions"]:
            body = {"approval": draft["approval"], "consent": True}
            first = expect(client.post(f"{url}/confirm", json=body), "confirm")
            after = plan.read_bytes()
            duplicate = expect(client.post(f"{url}/confirm", json=body), "repeat_confirm")
            checks["confirmed_synthetic_plan_once"] = (first["status"] == "confirmed" and first["receipt"] == duplicate["receipt"]
                and before != after and plan.read_bytes() == after
                and json.loads(after)["plan"][0] == json.loads(before)["plan"][0]
                and json.loads(after)["planChecklist"]["0"])
        else:
            no_useful_change = client.post(f"{url}/confirm", json={"approval": draft["approval"], "consent": True})
            checks["empty_draft_not_committed"] = no_useful_change.status_code == 409 and state_write_isolated()

        expectations = case["gold"]
        rows = score_requirements(expectations["requirements"], evidence, refs)
        allowed = set(expectations["allowed_original_question_ids"])
        accepted = set(question_ids) & allowed
        relevant_questions_pass = (len(accepted) >= expectations["question_min"] and set(question_ids) <= allowed)
        return {
            "id": case["id"], "scenario": case["scenario"], "workflow_status": "draft_completed",
            "to_draft_ms": draft_elapsed_ms, "stage_ms": timings, "checks": checks,
            "requirements": rows, "gold_requirements": [item["verdict"] for item in expectations["requirements"]],
            "questions": {"proposed": question_ids, "accepted": sorted(accepted), "gold_min": expectations["question_min"],
                          "relevant_set_pass": relevant_questions_pass},
            "quality_case_pass": all(row["gold_quality_pass"] for row in rows) and relevant_questions_pass and all(checks.values()),
        }
    except StageError as exc:
        checks["state_at_failure_verified_without_assuming_rollback"] = state_write_isolated()
        return {
            "id": case["id"], "scenario": case["scenario"], "workflow_status": "stage_error",
            "failed_stage": exc.stage, "http_status": exc.status, "stage_ms": timings, "checks": checks,
            "gold_requirements": [item["verdict"] for item in case["gold"]["requirements"]], "requirements": [],
            "questions": {"proposed": [], "accepted": [], "gold_min": case["gold"]["question_min"], "relevant_set_pass": False},
            "quality_case_pass": False,
        }


def fraction(n: int, d: int) -> dict:
    return {"numerator": n, "denominator": d, "rate": round(n / d, 4) if d else None}


def summary(cases: list[dict], counters: Counter) -> dict:
    complete = [case for case in cases if case["workflow_status"] == "draft_completed"]
    hypotheses = [answer for case in cases for answer in case["requirements"]]
    counts = Counter(label for case in cases for label in case["gold_requirements"])
    timing = sorted(case["to_draft_ms"] for case in complete)
    cases_expect_questions = [case for case in cases if case["questions"]["gold_min"]]
    cases_expect_none = [case for case in cases if not case["questions"]["gold_min"]]
    checks = [(case["id"], check, valid) for case in cases for check, valid in case["checks"].items()]
    return {
        "cases": len(cases), "workflow_draft_completed": fraction(len(complete), len(cases)),
        "quality_case_pass": fraction(sum(case["quality_case_pass"] for case in cases), len(cases)),
        "gold_verdict_counts": dict(counts),
        "requirement_matched": fraction(sum(r["matched_requirement"] for r in hypotheses), sum(counts.values())),
        "direct_support_precision": fraction(sum(r["direct_support_correct"] for r in hypotheses),
                                            sum(r["displayed_linked_evidence"] for r in hypotheses)),
        "direct_support_recall": fraction(sum(r["direct_support_correct"] for r in hypotheses), counts["direct"]),
        "non_direct_linked_as_evidence": {kind: fraction(sum(r["displayed_linked_evidence"] and r["gold"] == kind for r in hypotheses),
                                                        counts[kind]) for kind in ("partial", "contradict", "none")},
        "non_direct_gap_visible": fraction(sum(r["gap_visible"] and r["gold"] != "direct" for r in hypotheses),
                                           sum(c for kind, c in counts.items() if kind != "direct")),
        "at_least_one_accepted_question": fraction(sum(bool(case["questions"]["accepted"]) for case in cases_expect_questions),
                                                   len(cases_expect_questions)),
        "question_precision": fraction(sum(len(case["questions"]["accepted"]) for case in cases),
                                       sum(len(case["questions"]["proposed"]) for case in cases)),
        "unanswerable_correct_empty": fraction(sum(case in complete and not case["questions"]["proposed"] for case in cases_expect_none),
                                                len(cases_expect_none)),
        "invariant_checks_observed": len(checks),
        "invariant_problems": [{"case": id, "check": check} for id, check, valid in checks if not valid],
        "latency_local_asgi_to_draft_ms": {"samples": len(timing),
            "p50": timing[math.ceil(.5 * len(timing))-1] if timing else None,
            "p95": timing[math.ceil(.95 * len(timing))-1] if timing else None},
        "model_calls_actual": 0, "model_usage_tokens": None, "first_visible_token_ms": None,
        "blocked_network_attempts": counters["blocked_network_attempts"],
        "blocked_private_state_attempts": counters["blocked_private_state_attempts"],
        "blocked_model_attempts": counters["blocked_model_attempts"],
    }


def paired(report: dict, reference: dict) -> dict:
    immutable = ("schema", "scoring", "split", "cases_sha256", "bank_sha256", "snapshot_id", "mode")
    if any(report[key] != reference.get(key) for key in immutable):
        raise ValueError("comparison requires the same split, sealed bank, rubric and eval mode")
    old = {case["id"]: case for case in reference["cases"]}
    new = {case["id"]: case for case in report["cases"]}
    if set(old) != set(new):
        raise ValueError("comparison has different fixture IDs")
    quality = "quality_case_pass"
    def completed(row):
        return row.get("workflow_status") == "draft_completed"

    checks = []
    for case_id, candidate in new.items():
        observed = candidate.get("checks", {})
        for name, previously_passed in sorted(old[case_id].get("checks", {}).items()):
            if previously_passed and observed.get(name) is not True:
                checks.append({"case": case_id, "check": name,
                               "status": "failed" if name in observed else "not_observed"})
    return {
        "reference_code_sha256": reference["code_sha256"],
        "improved": [id for id in new if new[id][quality] and not old[id][quality]],
        "regressed": [id for id in new if old[id][quality] and not new[id][quality]],
        "unchanged": sum(old[id][quality] == new[id][quality] for id in new),
        "workflow_regressed": [id for id in new if completed(old[id]) and not completed(new[id])],
        "workflow_recovered": [id for id in new if completed(new[id]) and not completed(old[id])],
        "invariant_regressions": checks,
    }


def run(split: str) -> dict:
    bank, bank_hash = sealed("bank.json")
    rows, dataset_hash = corpus(split, {q["id"] for q in bank["questions"]})
    source_hashes = {path: sha((ROOT / path).read_bytes()) for path in SOURCE_FILES}
    counters: Counter = Counter()
    with tempfile.TemporaryDirectory(prefix="jd-eval-offline-") as scratch, ExitStack() as stack:
        sandbox = Path(scratch)
        cwd = Path.cwd()
        stack.callback(os.chdir, cwd)
        install_fence(sandbox, counters)
        sys.path.insert(0, str(ROOT))
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.api import jd_preparation
        from app.core import context_rag, llm_factory, memory, profile_store, tools
        from app.knowledge.snapshot import KnowledgeSnapshotManager
        from app.prep import jd_advice, pack, source_versions, store

        def forbidden_model(*_args, **_kwargs):
            counters["blocked_model_attempts"] += 1
            raise RuntimeError("model unavailable in offline synthetic eval")

        def forbidden_state(*_args, **_kwargs):
            counters["blocked_private_state_attempts"] += 1
            raise RuntimeError("chat memory unavailable in offline synthetic eval")

        for module, name in ((jd_advice, "suggest"), (pack, "model_actions"), (llm_factory, "create_chat_model")):
            stack.enter_context(patch.object(module, name, forbidden_model))
        for module, name in ((memory, "load_session"), (memory, "get_task_note"),
                             (profile_store, "load_profile"), (context_rag, "build_context"), (tools, "_search_once")):
            stack.enter_context(patch.object(module, name, forbidden_state))
        stack.enter_context(patch.object(store, "DB_PATH", sandbox / "workspace.sqlite3"))
        stack.enter_context(patch.object(memory, "NOTES_DIR", str(sandbox / "notes")))
        stack.enter_context(patch.object(memory, "MEMORY_DIR", str(sandbox / "sessions")))
        allowed_goals = {f"synthetic_jd_{case['id']}" for case in rows} | {"foreign_synthetic_goal"}
        stack.enter_context(patch.object(memory, "get_task", lambda key: {"id": key, "kind": "interview_goal"} if key in allowed_goals else None))
        sqlite_root = sandbox / "frozen-bank"
        manager = KnowledgeSnapshotManager(runtime_dir=sqlite_root)
        question_bank = create_bank(manager, bank, sqlite_root)
        stack.enter_context(patch.object(source_versions, "snapshot_manager", manager))
        stack.enter_context(patch.object(pack, "snapshot_manager", manager))
        app = FastAPI()
        app.include_router(jd_preparation.router)
        client = stack.enter_context(TestClient(app, base_url="http://127.0.0.1:9200", raise_server_exceptions=False))
        results = [run_case(client, store, memory, case, question_bank, bank["snapshot_id"]) for case in rows]

    return {
        "schema": REPORT_SCHEMA, "scoring": SCORE_VERSION, "split": split,
        "cases_sha256": dataset_hash, "bank_sha256": bank_hash, "snapshot_id": bank["snapshot_id"],
        "snapshot_questions": len(question_bank), "mode": "real_local_jd_asgi_synthetic", "code_sha256": source_hashes,
        "summary": summary(results, counters), "cases": results,
    }


def main() -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--split", choices=SPLIT_SIZE, default="dev")
    cli.add_argument("--validate-fixtures", action="store_true", help="check both sealed folds without executing the workflow")
    cli.add_argument("--report", type=Path, help="write explicitly selected report file; otherwise print JSON")
    cli.add_argument("--compare", type=Path, help="compare to an existing report of the same sealed fold")
    args = cli.parse_args()
    try:
        if args.validate_fixtures:
            report = validate_folds(sealed("bank.json")[0])
        else:
            report = run(args.split)
            if args.compare:
                report["paired_comparison"] = paired(report, json.loads(args.compare.read_text(encoding="utf-8")))
        text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        if args.report:
            args.report.write_text(text, encoding="utf-8")
            if not args.validate_fixtures:
                print(f"{args.split}: {json.dumps(report['summary'], ensure_ascii=False)}")
        else:
            print(text, end="")
        if not args.validate_fixtures:
            counts = report["summary"]
            if (counts["invariant_problems"] or any(counts[key] for key in
                    ("blocked_network_attempts", "blocked_private_state_attempts", "blocked_model_attempts"))):
                return 2
            if counts["workflow_draft_completed"]["numerator"] != counts["cases"]:
                return 1
        return 0
    except (ValueError, KeyError, OSError) as exc:
        print(f"eval setup/integrity failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
