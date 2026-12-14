"""Offline v3 scope, scorer and sealed-legacy transfer checks; opens no network."""
import argparse
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from scripts import eval_rag_v3 as a
from scripts.rag_eval_checks_v3 import judge_qc_v3,split_integrity,paired_all
from scripts.rag_eval_contract import load_suite,sha_bytes
from scripts.rag_eval_policy_v3 import execute


def preflight():
    dev,devdocs,_=a.load_fold("dev")
    held,helddocs,_=a.load_fold("holdout")
    result=split_integrity(dev,held,devdocs,helddocs)
    legacy_develop,ldoc,_=load_suite("dev",ROOT/"data/evals/rag/v2")
    legacy_held,hdoc,_=load_suite("holdout",ROOT/"data/evals/rag/v2")
    result["against_legacy_v2_surface_check"]=split_integrity(dev+held,legacy_develop+legacy_held,devdocs+helddocs,ldoc+hdoc)
    result["judging_qc"]=judge_qc_v3()
    return result


def legacy():
    splits={}
    for split in ("dev","holdout"):
        cases,docs,_=load_suite(split,ROOT/"data/evals/rag/v2")
        ref=ROOT/f"docs/eval/rag-v2-frozen-{split}.json"
        raw=ref.read_bytes()
        packed=json.loads(raw)
        if len(packed["rows"])!=len(cases) or packed["manifest"]["candidate_max"]!=a.K:
            raise ValueError("v2 report/fixture mismatch")
        public={d["id"]:{n:d[n] for n in ("id","title","text")} for d in docs}
        bank={d["id"]:d for d in docs}
        lookup={c["id"]:c for c in cases}
        rows=[]
        for r in packed["rows"]:
            q=lookup[r["case"]]
            if any(x["prefixes"]["4"]["budget_dropped"] for x in r["lanes"].values()):
                raise ValueError("v2 budget differs; cannot estimate legacy early confidence reliably")
            k=a.reference_cell(r["lanes"]["keyword"]["index_empty"],"keyword")
            v=a.reference_cell(r["lanes"]["vector"]["index_empty"],"vector")
            h=a.reference_cell(r["lanes"]["hybrid"]["index_empty"],"hybrid")
            cells={"keyword":k,"dense2":a.top(v,2),"dense4":v,"hybrid":h,"naive_backfill2":a.simple_backfill(k,v),
                   "scoped_backfill2":execute(q["query"],public,k,lambda:v)}
            for cell in cells.values():
                cell.update(observed_total_ms=None,observed_embedding_ms=None,policy_branch_ms=None,
                            latency_measured="none, compatibility replay on saved rank")
            rows.append({"case":q["id"],"stratum":q["design_stratum"],"label":q["label"],
                         "facet_total":len(q["facets"]),"arms":{m:a.score_cell(q,c,bank) for m,c in cells.items()}})
        splits[split]={"input_frozen_report_sha256":sha_bytes(raw),"used_cases":len(rows),
                       "aggregate":a.summarize(rows),"paired":paired_all(rows)}
    return {"scope":"24 legacy v2 cases; replays saved real-Qwen rankings, no new model, no latency, no tuning",
            "warning":"Legacy bank has no product ID in many queries; scope filter may have little to say.",
            "splits":splits}


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode",choices=("judge-qc","integrity","legacy"))
    p.add_argument("--out",type=Path)
    args=p.parse_args(argv)
    f= {"judge-qc":judge_qc_v3,"integrity":preflight,"legacy":legacy}[args.mode]
    data=json.dumps(f(),ensure_ascii=False,indent=2)+"\n"
    if args.out:
        if args.out.suffix!=".json" or ROOT/"data" in args.out.resolve().parents:
            p.error("cannot put reports among frozen data")
        with args.out.open("x",encoding="utf-8") as out:
            out.write(data)
    else:
        sys.stdout.write(data)

if __name__=="__main__":
    main()
