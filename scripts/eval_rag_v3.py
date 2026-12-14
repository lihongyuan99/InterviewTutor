"""Synthetic RAG v3 experiment. Explicit local Qwen only; no answer model."""
from __future__ import annotations

import argparse
from itertools import permutations
import json
from pathlib import Path
import random
import statistics
import sys
import tempfile
from time import perf_counter

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

from scripts import eval_rag_retrieval_ablation as prior
from scripts.rag_eval_contract import digest,doc_coverage,load_suite,require,sha_bytes

FIXTURES=ROOT/"data/evals/rag/v3"
STRATA=("literal","paraphrase_multi","hard_confusable")
ARMS=("keyword","dense2","dense4","hybrid","naive_backfill2","scoped_backfill2")
LOW_THRESHOLD=.5
K=4
BUDGET=4800
PAIRS_SHUFFLE=41072


def load_fold(split):
    cases,docs,seal=load_suite(split,FIXTURES)
    prefix="d3-" if split=="dev" else "h3-"
    require(len(cases)==18 and len({c["family"] for c in cases})==18,"wrong split count / repeated families")
    require(all(x["id"].startswith(prefix) and x["family"].startswith(prefix) for x in [*cases,*docs]),"fixture ID crossed split")
    require({s:sum(c["design_stratum"]==s for c in cases) for s in STRATA}==dict.fromkeys(STRATA,6),"unbalanced design")
    return cases,docs,seal


def top(cell,k):
    return {**cell,"rank":cell["rank"][:k]}


def report_status(keyword,dense,rank,route=None):
    return {"status":"completed","rank":rank,"vector_fired":False,"observed_total_ms":None,
            "observed_embedding_ms":None,"route":route,"operational":None,"source_policy_version":"unoptimized"}


def simple_backfill(keyword,dense):
    """Baseline intentionally does not test whether existing hit covers all requested facets."""
    if keyword["status"]!="completed":
        return {**report_status(keyword,dense,[],"keyword_error"),"status":"error","operational":keyword["status"]}
    if keyword["rank"]:
        return report_status(keyword,dense,keyword["rank"],"keyword_nonempty")
    if dense["status"]!="completed":
        return {**report_status(keyword,dense,[],"dense_error"),"status":"error","operational":dense["status"],"vector_fired":True}
    return {**report_status(keyword,dense,dense["rank"][:2],"empty_keyword_backfill"),"vector_fired":True}


def score_cell(case,cell,doc_map,repo=None,snapshot=None):
    rank=cell["rank"]
    if cell["status"] not in {"completed","degraded"}:
        return {**cell,"ids":[],"facets":[],"offered_facets":[],"required_ids":None,"gold_id_hits":[],"non_gold_candidates":None,"offered_ids":[]}
    use=[r["id"] for r in rank]
    if repo is not None:
        from app.interview import learn
        from scripts.eval_rag_three_arm import limit_context
        _,cites,_=limit_context([(repo.get(q),snapshot,0.0) for q in use],learn._question_context,BUDGET)
        offered=[x["question_id"] for x in cites]
    else:
        offered=use  # legacy/preflight replay bounded sources; no claim of production prompt fit
    result=prior.packed_score(case,use)
    return {**cell,"ids":use,"facets":result["covered_facets"],"offered_facets":doc_coverage(case,offered),
            "required_ids":result["required_ids"],"gold_id_hits":result["exact_id_hits"],
            "non_gold_candidates":result["non_gold_candidates"],"offered_ids":offered}


def reference_cell(cell,lane):
    return {"status":cell["status"],"rank":cell["rank"],"vector_fired":lane!="keyword",
            "observed_total_ms":cell["total_ms"],"observed_embedding_ms":cell["model_embedding_ms"],
            "operational":None if cell["status"]=="completed" else cell["status"],"source_policy_version":"production_method"}


def make_fixture_rows(args,scratch):
    from app.knowledge.retriever import KnowledgeRetriever
    from app.interview import learn
    require(learn._TOP_K==K and learn._SIMILARITY_THRESHOLD==LOW_THRESHOLD,"production threshold changed")
    cases,docs,seal=load_fold(args.split)
    bank={d["id"]:d for d in docs}
    public={d["id"]:{k:d[k] for k in ("id","title","text")} for d in docs}
    client=prior.LocalQwen(); result={"rows":[]}
    try:
        client.verify()
        manager,snap,repo,meta=prior.build_db(scratch,docs,"v3-"+args.split,client)
        result["bank"]={**meta,"snapshot":snap}
        r=KnowledgeRetriever(repository=repo,client=client)
        result["fixture_hashes"]={k:v for k,v in seal["sha256"].items() if k.startswith(args.split)}
        try:
            for i,case in enumerate(cases):
                order=tuple(permutations(("keyword","vector","hybrid")))[i%6]
                raw={lane:prior.rank_one(lane,r,bank,case,client,K,LOW_THRESHOLD) for lane in order}
                keyword=reference_cell(raw["keyword"],"keyword")
                dense=reference_cell(raw["vector"],"vector")
                arms={"keyword":keyword,"dense2":top(dense,2),"dense4":dense,
                      "hybrid":reference_cell(raw["hybrid"],"hybrid"),
                      "naive_backfill2":simple_backfill(keyword,dense)}
                if args.phase=="final":
                    from scripts.rag_eval_policy_v3 import execute
                    def seek(): return reference_cell(prior.rank_one("vector",r,bank,case,client,K,LOW_THRESHOLD),"vector")
                    from scripts.rag_eval_policy_v3 import sensitivity
                    t_route=perf_counter()
                    fresh_keyword=reference_cell(prior.rank_one("keyword",r,bank,case,client,K,LOW_THRESHOLD),"keyword")
                    arms["scoped_backfill2"]=execute(case["query"],public,fresh_keyword,seek)
                    arms["scoped_backfill2"]["observed_total_ms"]=prior.elapsed(t_route)
                    modes=sensitivity(case["query"],public,keyword,dense)
                    for q,v in modes.items():
                        v["policy_branch_ms"]=None
                        v["observed_total_ms"]=None
                        v["observed_embedding_ms"]=None
                        v["latency_measured"]="none: identical actual rank replay"
                        arms["sensitivity_"+q]=v
                result["rows"].append({"case":case["id"],"stratum":case["design_stratum"],"label":case["label"],
                                       "facet_total":len(case["facets"]),"run_order":order,
                                       "arms":{name:score_cell(case,c,bank,repo,snap) for name,c in arms.items()}})
            require(sha_bytes(manager.resolve(snap).db_path.read_bytes())==meta["db_initial_sha256"],"synthetic bank changed")
        finally:
            repo.close()
    except (ValueError,prior.EmbeddingUnavailable) as exc:
        result["stop_reason"]=str(exc)
    finally:
        result["local_qwen_embedding_posts"]=client.posts
        client.close()
    return result


def middle(samples):
    return round(statistics.median(samples),3) if samples else None


def summarize(rows):
    if not rows:
        return {}
    result={}
    for lane in rows[0]["arms"]:
        cases=[(r,r["arms"][lane]) for r in rows]
        good=[(r,x) for r,x in cases if x["status"]=="completed"]
        observed=[c["observed_total_ms"] for _,c in good if c["observed_total_ms"] is not None]
        result[lane]={"attempted_cases":len(cases),"completed":len(good),
                      "degraded":sum(c["status"]=="degraded" for _,c in cases),
                      "errors":sum(c["status"] not in {"completed","degraded"} for _,c in cases),
                      "vector_fire":sum(c["vector_fired"] for _,c in cases),
                      "facets_in_rank":sum(len(x["facets"]) for _,x in good),
                      "facets_in_prompt_budget":sum(len(x["offered_facets"]) for _,x in good),
                      "facet_denominator":sum(r["facet_total"] for r,_ in good),
                      "gold_ids_recalled":sum(len(x["gold_id_hits"]) for _,x in good),
                      "gold_ids_denominator":sum(x["required_ids"] for _,x in good),
                      "non_gold_candidates":sum(x["non_gold_candidates"] for _,x in good),
                      "candidates":sum(len(x["ids"]) for _,x in good),
                      "unanswerable_with_candidates":sum(r["label"]=="unanswerable" and bool(x["ids"]) for r,x in good),
                      "unanswerable_denominator":sum(r["label"]=="unanswerable" for r,_ in good),
                      "local_warm_median_ms":middle(observed),"timing_n":len(observed)}
    return result


def base_manifest(args):
    files=("scripts/eval_rag_v3.py","scripts/eval_rag_retrieval_ablation.py","scripts/rag_eval_policy_v3.py",
           "scripts/rag_eval_checks_v3.py","scripts/eval_rag_v3_seals.py","scripts/rag_eval_judge_v2.py","app/knowledge/retriever.py",
           "app/knowledge/repository.py","app/knowledge/search_index.py",
           "app/knowledge/indexer.py","app/core/embedding_client.py","app/interview/learn.py")
    return {"split":args.split,"phase":args.phase,"dataset":"interviewtutor-rag-v3-synthetic",
            "model":prior.EMBED_MODEL,"dimension":prior.EMBED_DIM,"topk":K,"threshold":LOW_THRESHOLD,"context_chars":BUDGET,
            "paths_sha256":{f:sha_bytes((ROOT/f).read_bytes()) for f in files if (ROOT/f).exists()},
            "timing_scope":"warm shared oMLX, rotating independent keyword/vector/hybrid arms; not provider cold start",
            "real_answer_model_requests":0,
            "measurement_note":"Dense2 is the same measured dense4 prefix; naive and sensitivity are rank replay, not independent requests or times; scoped is live end-to-end."}


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("phase",choices=("baseline","final"))
    p.add_argument("--real-local-qwen",action="store_true")
    p.add_argument("--synthetic-only",action="store_true")
    p.add_argument("--split",choices=("dev","holdout"),default="dev")
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args(argv)
    if not(a.real_local_qwen and a.synthetic_only):
        p.error("requires --real-local-qwen --synthetic-only; no generation endpoint exists")
    if a.phase=="baseline" and a.split!="dev":
        p.error("baseline runs development only")
    out=a.out.resolve()
    if out.exists() or out.suffix!=".json" or ROOT/"data" in out.parents:
        p.error("output must be new JSON outside fixture directory")
    with tempfile.TemporaryDirectory(prefix="interviewtutor-rag-v3-") as tmp:
        prior.sandbox(Path(tmp),"retrieval")
        result=make_fixture_rows(a,Path(tmp))
    result["manifest"]=base_manifest(a)
    result["aggregate"]=summarize(result["rows"])
    result["strata"]={s:summarize([r for r in result["rows"] if r["stratum"]==s]) for s in STRATA}
    if a.phase=="final":
        from scripts.rag_eval_checks_v3 import paired_all
        result["paired"]=paired_all(result["rows"])
        result["budget_losses"]=sum(len(x["facets"])-len(x["offered_facets"])
              for y in result["rows"] for x in y["arms"].values() if x["status"]=="completed")
    with out.open("x",encoding="utf-8") as f:
        json.dump(result,f,ensure_ascii=False,indent=2)
        f.write("\n")
    return 2 if result.get("stop_reason") or len(result["rows"])!=18 else 0


if __name__=="__main__":
    raise SystemExit(main())
