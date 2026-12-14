"""Additive RAG v2 guards; pure offline tests, no user state or newly seen holdout."""
import subprocess
import sys

import pytest

from scripts import eval_rag_v2 as driver
from scripts import rag_eval_judge_qc_v2 as qc
from scripts.rag_eval_judge_v2 import judge


def test_seeded_qc_improves_positive_coverage_without_false_pass():
    result=qc.run()
    assert result["expectation_agreement"]==result["count"]==17
    assert result["known_positive"]==8 and result["v1_positive_pass"]==5 and result["v2_positive_pass"]==8
    assert result["known_not_auto_passing"]==9
    assert result["v1_false_pass"]==result["v2_false_pass"]==0


def test_abstention_exact_subject_vs_confident_negation():
    def score(answer):
        return judge(qc.NONE,qc.BANK,answer,qc.SOURCES,list(qc.BANK),qc.SNAPSHOT)
    assert score("材料不足以回答。")["strict_pass"]
    assert score("恢复间隔未给出。")["strict_pass"]
    assert not score("档案时限未给出。")["strict_pass"]
    assert score("恢复间隔未给出；因此每秒都要检查。")["state"]=="manual_review_needed"


def test_same_numeric_reference_wrong_snapshot_is_not_valid_evidence():
    refs=[{**qc.SOURCES[0],"snapshot_id":"retired"}]
    obs=judge(qc.BASIC,qc.BANK,qc.BANK["seed-new"]["text"]+" [1]",refs,list(qc.BANK),qc.SNAPSHOT)
    assert obs["state"]=="invalid_evidence" and not obs["supported_facets"]


def test_family_strata_dev_known_without_loading_holdout(monkeypatch):
    original=driver.load_suite
    folds=[]
    def checked(which,root):
        assert which=="dev"
        folds.append(which)
        return original(which,root)
    monkeypatch.setattr(driver,"load_suite",checked)
    cases,docs,_=driver.load_fold("dev")
    assert folds==["dev"] and len(cases)==12 and len(docs)==22
    assert len({x["family"] for x in cases})==12
    assert {x["design_stratum"] for x in cases}==set(driver.DESIGN)


def test_postranking_lexical_profile_threshold_and_distinct_unanswerable():
    case={"facets":[{"allowed":[{"doc":"target"}]}]}
    memory={"target":{"title":"alpha","text":"beta gamma"},"near":{"title":"beta","text":"extra delta"}}
    assert driver.lexical_profile("sealed query",case,memory,lambda _: ["alpha","x","y","z","w"])["category"]=="low"
    assert driver.lexical_profile("sealed query",case,memory,lambda _: ["alpha","beta"])["category"]=="higher"
    assert driver.lexical_profile("sealed query",{"facets":[]},memory,lambda _: ["alpha"])["category"]=="unanswerable"


def test_top_k_keeps_real_prefix_and_budget_loss_not_success():
    detail={"status":"completed","rank":[{"id":"decoy"},{"id":"gold"}]}
    case={"facets":[{"id":"f","allowed":[{"doc":"gold"}]}]}
    prefixes=driver.rank_prefix(detail,case,lambda ids,b: (ids[:1],ids[1:]),99)
    assert prefixes["1"]["ranked_facets"]==[]
    assert prefixes["2"]["ranked_facets"]==["f"] and prefixes["2"]["offered_facets"]==[]
    assert prefixes["4"]["budget_dropped"]==["gold"] and prefixes["4"]["non_gold_candidates"]==1
    assert driver.rank_prefix({"status":"embedding_timeout"},case,lambda ids,b:(ids,[]),99)=={}


def test_error_not_zero_recall_and_paired_range_only_when_enough_cases():
    def row(f,better,failed=False):
        def prefix(fs):
            return {"4":{"ranked_facets":fs}}
        return {"facet_total":f,"lanes":{"keyword":{"prefixes":prefix([])},
                "hybrid":{"prefixes":{} if failed else prefix(["f"] if better else [])}}}
    rows=[row(1,True),row(1,False),row(1,True,True),row(0,False)]
    small=driver.paired_effect(rows,"keyword","hybrid")
    assert small["eligible_answerable_pairs"]==2 and small["excluded_operational_pairs"]==1
    assert small["mean_coverage_delta"]==.5 and small["empirical_case_resample_95pct_range"] is None
    rows.append(row(1,True))
    a=driver.paired_effect(rows,"keyword","hybrid")
    assert a["empirical_case_resample_95pct_range"] is not None
    assert a==driver.paired_effect(rows,"keyword","hybrid")


@pytest.mark.parametrize("argv",[
    ["retrieval"],["retrieval","--synthetic-only"],["judge-qc","--split","holdout"],
    ["judge-qc","--real-local-qwen"],
])
def test_cannot_accidentally_run_local_endpoint_or_holdout(argv):
    with pytest.raises(SystemExit) as e:
        driver.main(argv)
    assert e.value.code==2
