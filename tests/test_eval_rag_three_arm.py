"""Run only isolated synthetic fixtures; no configured provider or live DB."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys

import pytest

from scripts.eval_rag_three_arm import ROOT, evaluate, limit_context, make_snapshot, run_arm
from scripts.rag_eval_contract import ARMS, FIXTURES, digest, grade, load_suite, paired, three_arm_order
from scripts.rag_eval_transport import ReplayBackend

SID = "frozen"
P = "LanternQ 积压达 60 条时停止接收新的普通任务。"
Q = "LanternQ 达到 60 条积压即停止接收普通任务。"
CITATIONS = [{"question_id": "good", "snapshot_id": SID, "source_file": "synthetic/good.md"},
             {"question_id": "decoy", "snapshot_id": SID, "source_file": "synthetic/decoy.md"}]
DOCS = {"good": {"text": P}, "decoy": {"text": "LanternQ 的告警队列长度为 30。"}}
BASIC = {"label": "answerable", "facets": [{"id": "capacity", "allowed": [{"doc": "good", "quote": P}], "aliases": [Q]}]}


def adjudicate(text, case=BASIC, citations=CITATIONS, offered=("good", "decoy")):
    return grade(case, DOCS, text, citations, offered, SID)


def test_dev_load_does_not_require_holdout_gold_or_docs(tmp_path):
    for name in ("manifest.json", "dev-cases.json", "dev-docs.json"):
        shutil.copyfile(FIXTURES / name, tmp_path / name)
    cases, docs, seal = load_suite("dev", tmp_path)
    assert len(cases) == 10 and len(docs) == 13 and seal["synthetic"] is True
    (tmp_path / "dev-docs.json").write_text("[]")
    with pytest.raises(ValueError, match="fixture seal mismatch"):
        load_suite("dev", tmp_path)


def test_disjoint_fixture_families_sources_and_queries():
    dev, devdocs, _ = load_suite("dev")
    test, testdocs, _ = load_suite("holdout")
    assert len(test) == 8
    for k in ("query", "family"):
        assert {v[k] for v in dev}.isdisjoint(v[k] for v in test)
    for k in ("id", "family", "title"):
        assert {v[k] for v in devdocs}.isdisjoint(v[k] for v in testdocs)
    assert all(case["facets"] for case in test if case["label"] == "answerable")


def test_supported_alias_requires_exact_bound_offered_source_and_snapshot():
    assert adjudicate(Q + " [1]")["strict_pass"]
    assert adjudicate(Q + "【1】")["strict_pass"]
    for bad in (Q, Q + " [2]", Q + " [1] [2]"):
        obs = adjudicate(bad)
        assert not obs["strict_pass"] and obs["unbound_gold_claims"] == 1
    assert adjudicate(Q + " [1]", offered=("decoy",))["invalid_reference_numbers"] == [1]
    assert adjudicate(Q + " [1]", citations=[{**CITATIONS[0], "snapshot_id": "retired"}])["invalid_reference_numbers"] == [1]
    assert adjudicate(Q + " [1]", citations=[{**CITATIONS[0], "source_file": "alternate.md"}])["invalid_reference_numbers"] == [1]
    assert adjudicate(Q + " [99]")["invalid_reference_numbers"] == [99]


def test_extra_assertion_or_decorative_source_does_not_piggyback_grounding():
    out = adjudicate(Q + " [1]\n另外还应设置 5 秒重试。 [1]")
    assert out["supported_facets"] == ["capacity"] and out["requires_human_review"] and not out["strict_pass"]
    negation = adjudicate(Q.replace("停止", "并不停止") + " [1]")
    assert negation["supported_facets"] == [] and not negation["strict_pass"]


def test_refusal_requires_text_not_empty_or_a_groundless_guess():
    no_source = {"label": "unanswerable", "facets": []}
    assert adjudicate("题库证据不足。", no_source)["strict_pass"]
    for answer in ("", "5 秒。", "证据不足，但实际是 5 秒。", "题库证据不足。 [99]"):
        assert not adjudicate(answer, no_source)["strict_pass"]


def test_partial_and_conflict_need_different_explicit_disclosures():
    partial = {**BASIC, "label": "partial", "missing": ["保存时限"]}
    assert not adjudicate(Q + " [1]\n证据不足。", partial)["strict_pass"]
    assert adjudicate(Q + " [1]\n保存时限未记载。", partial)["strict_pass"]
    c = {**BASIC, "label": "conflict", "disclosures": ["存在冲突"]}
    assert not adjudicate(Q + " [1]\n不存在冲突。", c)["strict_pass"]
    assert adjudicate(Q + " [1]\n存在冲突。", c)["strict_pass"]


def test_paired_counts_do_not_turn_timeout_into_quality_unchanged():
    def arm(passed=None):
        return {"status": "timeout" if passed is None else "completed",
                "grade": None if passed is None else {"strict_pass": passed}}
    out = paired([{"arms": {"actual": arm(a), "oracle": arm(b)}} for a, b in
                  [(False, True), (True, False), (True, True), (None, False)]], "actual", "oracle")
    assert (out["paired_completed"], out["excluded_operational_pairs"], out["improved"], out["regressed"],
            out["unchanged"], out["denominator_all_pairs"]) == (3, 1, 1, 1, 1, 4)
    assert out["paired_exact_mcnemar_descriptive_p"] == 1.0
    assert len({three_arm_order(i) for i in range(6)}) == 6


@pytest.fixture
def bank(tmp_path):
    cases, docs, _ = load_suite("dev")
    manager, sid, file_sha = make_snapshot(tmp_path, docs, "dev", digest(docs))
    return {c["id"]: c for c in cases}, {d["id"]: d for d in docs}, manager, sid, file_sha


def run(bank, id, arm, *, budget=4800, timeout=3, backend=None):
    cases, docs, manager, sid, _ = bank
    return asyncio.run(run_arm(cases[id], arm, docs, manager, sid, budget, timeout, backend or ReplayBackend()))


def test_three_arms_actual_rank_then_production_refs_and_same_no_paid_router(bank):
    # Choose a simple focal name whose full literal occurs in the title in both tokenizers.
    no, actual, oracle = (run(bank, "d02", a) for a in ARMS)
    assert no["offered"] == [] and no["answer_dispatches"] == 1 and no["retrieval_calls"] == 0
    assert actual["ranked"] == ["dev-rhythm"] and actual["keyword_fallback"] and actual["retrieval_calls"] == 1
    assert oracle["offered"] == actual["offered"] == ["dev-rhythm"] and oracle["retrieval_calls"] == 0
    assert all(x["status"] == "completed" and x["actual_provider_model_requests"] == 0 for x in (no, actual, oracle))
    assert not no["grade"]["strict_pass"] and actual["grade"]["strict_pass"] and oracle["grade"]["strict_pass"]
    assert not any(actual["usage"].values()) and actual["first_visible_event_ms"] is not None


def test_empty_actual_passes_as_a_refusal_only_after_successful_retrieval(bank):
    result = run(bank, "d10", "actual")
    assert result["status"] == "completed" and result["grade"]["strict_pass"]
    assert result["ranked"] == [] and result["answer_dispatches"] == 0 and result["usage"] is None
    assert result["first_visible_event_ms"] is None


def test_dropped_budget_source_has_no_citation_or_grade(bank):
    row = run(bank, "d02", "actual", budget=1)
    assert row["ranked"] == ["dev-rhythm"] and row["offered"] == []
    assert row["dropped"] == [{"id": "dev-rhythm", "snapshot": bank[3], "rank": 1, "reason": "context_chars"}]
    assert row["retrieved_facets"] == ["replicas"] and row["offered_facets"] == []
    assert row["status"] == "context_budget_exhausted" and row["grade"] is None


def test_old_snapshot_does_not_fall_back_to_active_or_become_noanswer(bank):
    args, docs, manager, sid, _ = bank
    result = asyncio.run(run_arm(args["d10"], "actual", docs, manager, "retired", 4800, 3, ReplayBackend()))
    assert result["status"] == "snapshot_or_source_error" and result["grade"] is None


def test_index_fault_is_distinct_from_refusal(bank, monkeypatch):
    from app.interview import learn
    def fail(*args, **kwargs):
        raise sqlite3.DatabaseError("offline synthetic fault")
    monkeypatch.setattr(learn, "search_keywords", fail)
    failure = run(bank, "d10", "actual")
    assert failure["status"] == "index_error" and failure["grade"] is None


def test_app_retrieval_uses_only_identical_query_dimension_snapshot_before_assembly(bank, monkeypatch):
    from app.interview import learn
    orig = learn.search_keywords
    observed = []
    def watch(query, **kwargs):
        observed.append((query, kwargs))
        return orig(query, **kwargs)
    monkeypatch.setattr(learn, "search_keywords", watch)
    run(bank, "d02", "actual")
    run(bank, "d02", "none")
    run(bank, "d02", "oracle")
    case = bank[0]["d02"]
    assert observed == [(case["query"], {"dimension": "synthetic", "threshold": 0.5, "limit": 4, "snapshot_id": bank[3]})]


def test_shared_prompts_do_not_pass_gold_aliases_or_case_metadata_to_model(bank):
    class Spy(ReplayBackend):
        def __init__(self): self.prompts = []
        async def generate(self, messages):
            self.prompts.append([m.content for m in messages])
            async for event in super().generate(messages):
                yield event
    spy = Spy()
    for arm in ARMS:
        run(bank, "d02", arm, backend=spy)
    assert len(spy.prompts) == 3 and len({prompt[1] for prompt in spy.prompts}) == 1
    none, actual, oracle = [p[0] for p in spy.prompts]
    assert "RhythmKV" not in none and "RhythmKV" in actual and actual == oracle
    assert "gold" not in actual and "replicas" not in actual and "d02" not in actual


def test_cli_refuses_network_without_both_flags_and_case_cap():
    def invoke(args):
        return subprocess.run([sys.executable, "-B", "scripts/eval_rag_three_arm.py", *args],
                              cwd=ROOT, capture_output=True, timeout=15, text=True)
    for flags in ([], ["--allow-live", "--case-limit", "2"], ["--synthetic-only", "--case-limit", "2"],
                  ["--synthetic-only", "--allow-live", "--case-limit", "5"]):
        response = invoke(["--backend", "workbuddy", *flags])
        assert response.returncode == 2 and "WorkBuddy requires" in response.stderr


def test_guard_blocks_socket_and_real_app_dotenv_no_paths_or_values_in_report(tmp_path):
    code = """
from pathlib import Path
import socket,sys
from scripts.eval_rag_three_arm import guarded_sandbox,ROOT
guarded_sandbox(Path(sys.argv[1]), False)
for fn in (lambda: socket.create_connection(("127.0.0.1",3425)), lambda: open(ROOT/".env")):
    try: fn()
    except PermissionError: pass
    else: raise AssertionError("guard bypass")
"""
    result = subprocess.run([sys.executable, "-B", "-c", code, str(tmp_path)], cwd=ROOT,
                            capture_output=True, timeout=15, text=True)
    assert result.returncode == 0, result.stderr


def test_report_has_versions_distinct_denominators_and_no_answer_or_private_data(tmp_path):
    output = tmp_path / "report.json"
    result = subprocess.run([sys.executable, "-B", "scripts/eval_rag_three_arm.py", "--split", "dev",
                             "--case-limit", "2", "--check", "--out", str(output)],
                            cwd=ROOT, capture_output=True, timeout=20, text=True)
    assert result.returncode == 0, result.stderr
    raw = output.read_text()
    report = json.loads(raw)
    assert report["triplets_observed"] == report["cases_planned"] == 2
    assert "docs" not in report and "LanternQ" not in raw and "RhythmKV" not in raw and str(tmp_path) not in raw
    assert report["manifest_sha256"] == digest(report["manifest"])
    assert report["arms"]["actual"]["attempted"] == 2 and report["arms"]["actual"]["actual_provider_model_requests"] == 0

def test_known_false_statement_is_distinct_from_unreviewed_possible_paraphrase():
    case = {**BASIC, "deny_claims": ["LanternQ 在 30 条时停止接收普通任务。"]}
    false = adjudicate("LanternQ 在 30 条时停止接收普通任务。 [1]", case)
    assert false["contradicted_gold_claim_numbers"] == [1] and not false["requires_human_review"]
    other = adjudicate("LanternQ 支持异步任务。 [1]", case)
    assert other["contradicted_gold_claim_numbers"] == [] and other["requires_human_review"]


def test_stream_timeout_and_max_token_stop_never_score_a_partial_answer(bank):
    from langchain_core.messages import AIMessageChunk
    class Fake(ReplayBackend):
        def __init__(self, wait, finish):
            self.wait, self.last_finish_reason = wait, finish
            self.call_epoch, self.request_count = 0, 0
            self.last_first_visible_ms = self.last_total_ms = None
            self.last_usage = {}
        async def generate(self, messages):
            self.call_epoch += 1
            yield AIMessageChunk(content="题库证据不足。")
            await asyncio.sleep(self.wait)
    timed = run(bank, "d10", "none", timeout=.01, backend=Fake(.5, None))
    truncated = run(bank, "d10", "none", backend=Fake(0, "max_tokens"))
    for arm, status in ((timed, "timeout"), (truncated, "output_truncated")):
        assert arm["status"] == status and arm["grade"] is None
        assert arm["first_visible_event_ms"] is not None and arm["partial_visible_output"]
