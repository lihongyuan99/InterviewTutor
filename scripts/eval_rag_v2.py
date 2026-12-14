"""Offline v2 judge or locked synthetic local-Qwen retrieval benchmark; never generates answers."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import random
import statistics
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from scripts import eval_rag_retrieval_ablation as old
from scripts.rag_eval_contract import doc_coverage, load_suite, require, sha_bytes
from scripts.rag_eval_judge_qc_v2 import run as judge_qc

FIXTURES=ROOT/"data/evals/rag/v2"
DESIGN=("low_overlap","hard_negative","conflict_scope","control")
KS=(1,2,4)
LOW_MAX=.40
BOOTSTRAP=1000
SEED=70214


def load_fold(which):
    cases,docs,seal=load_suite(which,FIXTURES)
    prefix="d2-" if which=="dev" else "h2-"
    require(len(cases)==12 and all(c["id"].startswith(prefix) and c["family"].startswith(prefix) for c in cases),
            "fixture family crossed development/holdout isolation")
    require(set(c["design_stratum"] for c in cases)==set(DESIGN),"missing benchmark design stratum")
    require(all(d["id"].startswith(prefix) and d["family"].startswith(prefix) for d in docs),"bank family escaped fixture split")
    return cases,docs,seal


def lexical_profile(query,case,docs,extract_keywords):
    tokens=list(dict.fromkeys(extract_keywords(query)))
    gold={a["doc"] for f in case["facets"] for a in f["allowed"]}
    if not gold or not tokens:
        return {"category":"unanswerable" if not gold else "tokenization_empty","max_gold_query_term_fraction":None,
                "query_token_count":len(tokens)}
    overlap=max(sum(x.casefold() in (docs[d]["title"]+" "+docs[d]["text"]).casefold() for x in tokens)/len(tokens) for d in gold)
    return {"category":"low" if overlap<=LOW_MAX else "higher","max_gold_query_term_fraction":round(overlap,4),
            "query_token_count":len(tokens)}


def percentiles(items):
    if not items:
        return None
    items=sorted(items)
    return [round(items[int((len(items)-1)*.025)],4),round(items[int((len(items)-1)*.975)],4)]


def paired_effect(rows,first,second,k=4):
    eligible=[]; unavailable=0
    for r in rows:
        x,y=(r["lanes"][lane]["prefixes"].get(str(k)) for lane in (first,second))
        if x is None or y is None:
            unavailable+=1
        elif r["facet_total"]:
            eligible.append((len(y["ranked_facets"])-len(x["ranked_facets"]))/r["facet_total"])
    rng=random.Random(SEED)
    sim=[statistics.mean(rng.choices(eligible,k=len(eligible))) for _ in range(BOOTSTRAP)] if eligible else []
    return {"eligible_answerable_pairs":len(eligible),"excluded_operational_pairs":unavailable,
            "gain_cases":sum(x>0 for x in eligible),"loss_cases":sum(x<0 for x in eligible),
            "same_cases":sum(x==0 for x in eligible),"mean_coverage_delta":round(statistics.mean(eligible),4) if eligible else None,
            "empirical_case_resample_95pct_range":percentiles(sim) if len(eligible)>=3 else None,
            "resamples":BOOTSTRAP if len(eligible)>=3 else 0,
            "note":"Purpose-built synthetic cases; paired descriptive range, not population assurance."}


def rank_prefix(ranking,case,clock,budget):
    if ranking["status"]!="completed":
        return {}
    prefixes={}
    for k in KS:
        ids=[r["id"] for r in ranking["rank"][:k]]
        offered,dropped=clock(ids,budget)
        detail=old.packed_score(case,ids)
        prefixes[str(k)]={"ids":ids,"offered":offered,"budget_dropped":dropped,
                         "ranked_facets":detail["covered_facets"],"offered_facets":doc_coverage(case,offered),
                         "ranked_id_hits":detail["exact_id_hits"],"required_ids":detail["required_ids"],
                         "non_gold_candidates":detail["non_gold_candidates"],"candidate_count":len(ids),
                         "noanswer_candidates":detail["unanswerable_had_candidates"]}
    return prefixes


def summary(rows):
    def one(rows,arm,k):
        cells=[r["lanes"][arm]["prefixes"].get(str(k)) for r in rows]
        available=[(r,c) for r,c in zip(rows,cells) if c is not None]
        return {"attempted":len(rows),"available":len(available),"operational_failures":len(rows)-len(available),
                "facet_denominator_available":sum(r["facet_total"] for r,_ in available),
                "facets_in_rank":sum(len(x["ranked_facets"]) for _,x in available),
                "facets_after_context_budget":sum(len(x["offered_facets"]) for _,x in available),
                "id_denominator_available":sum(x["required_ids"] for _,x in available),
                "ids_in_rank":sum(len(x["ranked_id_hits"]) for _,x in available),
                "non_gold_candidates":sum(x["non_gold_candidates"] for _,x in available),
                "candidate_count":sum(x["candidate_count"] for _,x in available),
                "unanswerable_with_candidates":sum(x["noanswer_candidates"] is True for _,x in available),
                "unanswerable_available":sum(x["noanswer_candidates"] is not None for _,x in available)}
    def block(rs):
        return {"counts":{str(k):{a:one(rs,a,k) for a in old.LANES} for k in KS},
                "paired_at_4":{f"{a}_to_{b}":paired_effect(rs,a,b) for a,b in (
                    ("keyword","vector"),("keyword","hybrid"),("vector","hybrid"))}}
    return {"all":block(rows),
            "by_design":{d:block([r for r in rows if r["design_stratum"]==d]) for d in DESIGN},
            "by_measured_lexical_overlap":{d:block([r for r in rows if r["lexical"]["category"]==d])
                                           for d in ("low","higher","unanswerable","tokenization_empty")}}


def latency(rows):
    out={}
    for lane in old.LANES:
        bundle={}
        for phase in ("index_empty","index_warm"):
            observed=[r["lanes"][lane][phase] for r in rows if r["lanes"][lane][phase]["status"]=="completed"]
            bundle[phase]={k:{"median":round(statistics.median(values),2) if values else None,"n":len(values)}
                           for k in ("total_ms","model_embedding_ms")
                           for values in [[m[k] for m in observed if m[k] is not None]]}
        out[lane]=bundle
    return out


def retrieval(args,scratch):
    from app.interview import learn
    from app.knowledge import search_index
    from app.knowledge.retriever import KnowledgeRetriever
    files=("scripts/eval_rag_v2.py","scripts/rag_eval_judge_v2.py","scripts/rag_eval_judge_qc_v2.py")
    config={"dataset":"synthetic-rag-zh-v2","split":args.split,"top_k_prefixes":KS,"candidate_max":4,
            "score_threshold":old.EXPECTED_THRESHOLD,"context_char_budget":old.OUTPUT_BUDGET,
            "lexical_low_max":LOW_MAX,"code_sha256":{s:sha_bytes((ROOT/s).read_bytes()) for s in files},
            "embed_model":old.EMBED_MODEL,"embed_dimension":old.EMBED_DIM,"retrieval_production_code":old.manifest()}
    require(learn._TOP_K==old.EXPECTED_K and learn._SIMILARITY_THRESHOLD==old.EXPECTED_THRESHOLD,
            "production defaults changed before the ablation")
    client=old.LocalQwen()
    out={"manifest":config,"rows":[]}
    try:
        client.verify()
        cases,docs,seal=load_fold(args.split)
        out["sealed_file_sha256"]={k:v for k,v in seal["sha256"].items() if k.startswith(args.split)}
        mgr,snap,repo,build=old.build_db(scratch,docs,"v2-"+args.split,client)
        out["manifest"]["deterministic_rank_profile"]="alternating-order real Qwen fresh embedding each lane/phase"
        out["manifest"]["runtime_warmth"]="existing oMLX remains running; index_empty means this evaluator's index cache, not model cold boot"
        out["bank"]={**build,"snapshot_id":snap}
        try:
            retriever=KnowledgeRetriever(repository=repo,client=client)
            public={d["id"]:d for d in docs}
            def context(ids,budget):
                _,refs,drops=old.base.limit_context([(repo.get(q),snap,0.0) for q in ids],learn._question_context,budget)
                return [r["question_id"] for r in refs],[r["id"] for r in drops]
            for i,q in enumerate(cases):
                order=old.ORDERS[i%len(old.ORDERS)]
                entries={d:{} for d in old.LANES}
                for lane in order:
                    with search_index._index_lock:
                        search_index._indexes.clear()
                    entries[lane]["index_empty"]=old.rank_one(lane,retriever,public,q,client,4,old.EXPECTED_THRESHOLD)
                for lane in reversed(order):
                    entries[lane]["index_warm"]=old.rank_one(lane,retriever,public,q,client,4,old.EXPECTED_THRESHOLD)
                # Gold-only lexical/claim/scoring diagnostics run strictly AFTER ranking.
                lex=lexical_profile(q["query"],q,public,retriever._extract_keywords)
                for lane,item in entries.items():
                    item["prefixes"]=rank_prefix(item["index_empty"],q,context,old.OUTPUT_BUDGET)
                    item["same_order_warm_index"]=(item["index_empty"]["status"]==item["index_warm"]["status"]=="completed"
                            and [r["id"] for r in item["index_empty"]["rank"]]==[r["id"] for r in item["index_warm"]["rank"]])
                out["rows"].append({"case":q["id"],"label":q["label"],"design_stratum":q["design_stratum"],
                                    "facet_total":len(q["facets"]),"lexical":lex,"run_order":order,"lanes":entries})
            require(sha_bytes(mgr.resolve(snap).db_path.read_bytes())==build["db_initial_sha256"],"synthetic frozen index was mutated")
        finally:
            repo.close()
    except (ValueError,old.EmbeddingUnavailable) as exc:
        out["stop_reason"]=str(exc)
    finally:
        out["embedding_posts"]=client.posts
        client.close()
    out["summary"]=summary(out["rows"]) if out["rows"] else None
    out["latency"]=latency(out["rows"]) if out["rows"] else None
    out["real_answer_requests"]=0
    return out


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode",choices=["judge-qc","retrieval"])
    p.add_argument("--split",choices=("dev","holdout"),default="dev")
    p.add_argument("--real-local-qwen",action="store_true")
    p.add_argument("--synthetic-only",action="store_true")
    p.add_argument("--out",type=Path)
    args=p.parse_args(argv)
    out=args.out.resolve() if args.out else None
    if out and (out.suffix!=".json" or out.exists() or ROOT/"data" in out.parents):
        p.error("output must be a new .json, outside sealed sources")
    if args.mode=="judge-qc":
        if args.real_local_qwen or args.synthetic_only or args.split!="dev":
            p.error("pure judge QC never contacts models or reads holdout")
        result=judge_qc()
        status=0 if result["expectation_agreement"]==result["count"] else 2
    else:
        if not (args.real_local_qwen and args.synthetic_only):
            p.error("requires explicit local Qwen and sealed synthetic-only opt-ins")
        with tempfile.TemporaryDirectory(prefix="interviewtutor-rag-v2-") as scratch:
            old.sandbox(Path(scratch),"retrieval")
            result=retrieval(args,Path(scratch))
        status=2 if result.get("stop_reason") or any(
            not t["same_order_warm_index"] for row in result["rows"] for t in row["lanes"].values()) else 0
    raw=json.dumps(result,ensure_ascii=False,indent=2)+"\n"
    if out:
        with out.open("x",encoding="utf-8") as f: f.write(raw)
    else:
        sys.stdout.write(raw)
    return status


if __name__=="__main__":
    raise SystemExit(main())
