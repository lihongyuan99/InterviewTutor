"""Post-freeze keyword score eligibility diagnosis: no DB/model/re-ranking."""
from __future__ import annotations
import argparse
import importlib.util
import json
from pathlib import Path
from statistics import median
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from scripts.eval_rag_v3 import LOW_THRESHOLD,load_fold
from app.knowledge.retriever import KnowledgeRetriever


def stats(a):
    return {"n":len(a),"min":min(a),"median":median(a),"max":max(a)} if a else {"n":0}


def score_eligibility(case,docs):
    atoms=KnowledgeRetriever._extract_keywords(case["query"])
    bodies=[d["title"]+" "+d["text"]+" []" for d in docs]
    if not atoms:
        return 0,0.0
    # Equivalent to production substring hit / distinct query-token count, on
    # synthetic docs with no tags. No retrieval, comparison policy, or tuning.
    top=max(sum(k in body for k in atoms)/len(atoms) for body in bodies)
    return len(atoms),top


def inspect():
    out={"tokenizer":"jieba" if importlib.util.find_spec("jieba") else "project_fallback_contiguous_chinese",
         "unchanged_active_threshold":LOW_THRESHOLD,"scope":"post-freeze score diagnosis; no embedding, no database, no new retrieval, no alternate threshold evaluated",
         "folds":{}}
    for split in ("dev","holdout"):
        cases,docs,_=load_fold(split)
        raw=json.loads((ROOT/f"docs/eval/rag-v3-{split}-final.json").read_bytes())
        observed={r["case"]:bool(r["arms"]["keyword"]["rank"]) for r in raw["rows"]}
        known_rows=raw["bank"]["embedded"]
        rows=[]
        for c in cases:
            n,top=score_eligibility(c,docs)
            rows.append({"case":c["id"],"stratum":c["design_stratum"],"terms":n,"best_formula_score":round(top,6),
                         "eligible_at_frozen_threshold":top>=LOW_THRESHOLD,"returned_any_in_original_run":observed[c["id"]]})
        out["folds"][split]={
            "pinned_corpus_docs":len(docs),"real_index_docs":known_rows,
            "matches_original_observed_eligibility":sum(r["eligible_at_frozen_threshold"]==r["returned_any_in_original_run"] for r in rows),
            "best_keyword_scores":stats([r["best_formula_score"] for r in rows]),
            "by_stratum":{name:{"best_scores":stats([r["best_formula_score"] for r in rows if r["stratum"]==name]),
                                "query_term_counts":stats([r["terms"] for r in rows if r["stratum"]==name])}
                          for name in ("literal","paraphrase_multi","hard_confusable")},
            "case_rows":rows}
    return out


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out",type=Path)
    a=p.parse_args()
    raw=json.dumps(inspect(),ensure_ascii=False,indent=2)+"\n"
    if a.out:
        with a.out.open("x",encoding="utf-8") as f:
            f.write(raw)
    else:
        sys.stdout.write(raw)

if __name__=="__main__":
    main()
