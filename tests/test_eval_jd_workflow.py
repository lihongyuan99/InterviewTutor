"""Runner integrity and honest grading; model/candidate quality is reported, not hidden."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

from scripts import eval_jd_workflow as jd


def test_two_sealed_folds_are_family_disjoint_and_all_gold_verdicts_exist():
    bank, _ = jd.sealed("bank.json")
    stats = jd.validate_folds(bank)
    assert {key: value["cases"] for key, value in stats.items()} == {"dev": 18, "holdout": 12}
    assert all(set(row["verdicts"]) == set(jd.VERDICTS) for row in stats.values())


def test_source_can_be_exact_and_still_be_counterevidence():
    label = {"id": "req-1", "jd_section": 0, "jd_span": "负责上线 Python 服务。",
             "verdict": "contradict", "permissible_resume_spans": [
                 {"section": 0, "span": "未部署 Python 服务。", "role": "counterevidence"}
             ], "missing_or_ask": ["生产部署"]}
    observed = {"id": "J1", "requirement": {"section_index": 0}, "evidence": {"id": "R1", "section_index": 0},
                "missing_keywords": []}
    score = jd.score_requirements([label], [observed], {
        "J1": "负责上线 Python 服务。", "R1": "未部署 Python 服务。",
    })[0]
    assert score["permitted_span_role"] == "counterevidence"
    assert not score["direct_support_correct"] and score["unsupported_or_wrong_evidence_signal"]
    assert not score["gap_visible"] and not score["gold_quality_pass"]


def test_comparison_disallows_mixed_fold_or_corpus_and_preserves_paired_flips():
    report = dict(schema="r", scoring="rules", split="dev", cases_sha256="fixtures",
                  bank_sha256="bank", snapshot_id="pinned", mode="offline", code_sha256={},
                  cases=[{"id": "a", "quality_case_pass": False}, {"id": "b", "quality_case_pass": True}])
    other = {**report, "cases":[{"id":"a","quality_case_pass":True},{"id":"b","quality_case_pass":False}]}
    diff = jd.paired(report, other)
    assert diff["improved"] == ["b"] and diff["regressed"] == ["a"]
    for change in ({"split":"holdout"}, {"bank_sha256":"wrong"}, {"scoring":"different"}):
        with pytest.raises(ValueError):
            jd.paired(report, {**other, **change})


def test_real_default_cli_runs_dev_offline_and_never_uses_holdout(tmp_path):
    output = tmp_path / "report.json"
    root = Path(jd.ROOT)
    attempt = subprocess.run([sys.executable, "-B", str(root / "scripts/eval_jd_workflow.py"),
                              "--report", str(output)],
                             cwd=tmp_path, text=True, capture_output=True, timeout=35)
    assert attempt.returncode == 0, attempt.stderr + attempt.stdout
    record = json.loads(output.read_text())
    assert record["split"] == "dev" and len(record["cases"]) == 18
    assert record["summary"]["workflow_draft_completed"]["numerator"] == 18
    assert not record["summary"]["invariant_problems"]
    assert record["summary"]["model_calls_actual"] == 0
    assert record["summary"]["model_usage_tokens"] is record["summary"]["first_visible_token_ms"] is None
    assert all(record["summary"][name] == 0 for name in (
        "blocked_network_attempts", "blocked_model_attempts", "blocked_private_state_attempts"))
    assert all(row["id"].startswith("d") for row in record["cases"])


def test_paired_report_exposes_operational_regression_even_when_quality_was_already_bad():
    identity = dict(schema="r", scoring="rules", split="dev", cases_sha256="fixed",
                    bank_sha256="bank", snapshot_id="pinned", mode="offline", code_sha256={})
    prior = {**identity, "cases":[{"id":"a","quality_case_pass":False,"workflow_status":"draft_completed",
                                 "checks":{"scope":True,"quote":True}},
                                {"id":"b","quality_case_pass":False,"workflow_status":"stage_error","checks":{}}]}
    current = {**identity, "cases":[{"id":"a","quality_case_pass":False,"workflow_status":"stage_error",
                                   "checks":{"scope":False}},
                                  {"id":"b","quality_case_pass":False,"workflow_status":"draft_completed","checks":{"scope":True}}]}
    change = jd.paired(current, prior)
    assert change["unchanged"] == 2 and change["regressed"] == []
    assert change["workflow_regressed"] == ["a"] and change["workflow_recovered"] == ["b"]
    assert change["invariant_regressions"] == [
        {"case":"a","check":"quote","status":"not_observed"},
        {"case":"a","check":"scope","status":"failed"},
    ]
