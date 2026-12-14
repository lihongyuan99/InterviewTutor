"""Gold-side reporting and controlled citation sanity checks; not candidate routing."""
from __future__ import annotations
import itertools
import random
import re
import statistics
import unicodedata

from scripts.rag_eval_judge_v2 import judge as judge_v2

SEED=41072
RESAMPLES=1000


def pair(rows,first,second):
    values=[]
    excluded=0
    for row in rows:
        f,t=(row["arms"].get(a) for a in (first,second))
        if not f or not t or f["status"]!="completed" or t["status"]!="completed":
            excluded+=1
        elif row["facet_total"]:
            values.append((len(t["offered_facets"])-len(f["offered_facets"]))/row["facet_total"])
    rs=random.Random(SEED)
    sims=sorted(statistics.mean(rs.choices(values,k=len(values))) for _ in range(RESAMPLES)) if len(values)>=3 else []
    return {"complete_answerable_pairs":len(values),"excluded_operational_pairs":excluded,
            "gain_cases":sum(x>0 for x in values),"loss_cases":sum(x<0 for x in values),"tie_cases":sum(x==0 for x in values),
            "mean_delta":round(statistics.mean(values),4) if values else None,
            "descriptive_resample_95pct": [round(sims[24],4),round(sims[974],4)] if sims else None}


def paired_all(rows):
    pairs=[("keyword","dense2"),("keyword","scoped_backfill2"),("naive_backfill2","scoped_backfill2"),("dense2","scoped_backfill2")]
    return {"all":{f"{a}_to_{b}":pair(rows,a,b) for a,b in pairs},
            "by_stratum":{name:{f"{a}_to_{b}":pair([r for r in rows if r["stratum"]==name],a,b) for a,b in pairs}
                         for name in sorted({r["stratum"] for r in rows})},
            "warning":"Small purposive strata; case resampling describes these rows, not model/system generalization."}


def compact(text):
    return re.sub(r"[\W_]+","",unicodedata.normalize("NFKC",text).casefold())


def shingles(text):
    w=compact(text)
    return {w[j:j+3] for j in range(len(w)-2)}


def overlap(u,v):
    a,b=shingles(u),shingles(v)
    return len(a&b)/len(a|b) if a|b else 0


def split_integrity(first,second,bank_first,bank_second):
    def unique(rows,k):
        q=[compact(x[k]) for x in rows]
        if len(q)!=len(set(q)):
            raise ValueError("within-split duplicate "+k)
        return set(q)
    families=({x["family"] for x in first},{x["family"] for x in second})
    if families[0]&families[1]:
        raise ValueError("cross-split scenario family leak")
    if unique(first,"query")&unique(second,"query"):
        raise ValueError("cross-split normalized query duplicate")
    if unique(bank_first,"text")&unique(bank_second,"text"):
        raise ValueError("cross-split normalized source duplicate")
    suspected=[(u["id"],v["id"]) for u,v in itertools.product(first,second) if overlap(u["query"],v["query"])>=.80]
    # Constrained, automated surface leakage guard; not a semantic paraphrase proof.
    if suspected:
        raise ValueError("very-high lexical-overlap cross-split queries: "+str(len(suspected)))
    return {"dev_cases":len(first),"holdout_cases":len(second),"dev_docs":len(bank_first),"holdout_docs":len(bank_second),
            "unique_case_families":len(families[0]|families[1]),"normalized_duplicate_queries":0,"source_exact_duplicates":0,
            "suspected_cross_split_trigram_jaccard_ge_0_80":len(suspected),
            "limit":"Surface leakage detection plus independently authored folds, not general duplicate meaning detection."}


def judge_v3(case,bank,answer,citations,offered,snapshot):
    # Use only title already exposed by app source cards and exact frozen bank.
    # A contradictory display title mismatched with qid is a provenance error,
    # while missing title is presentational-review rather than a made-up fact.
    remap=[]; mismatch=[]
    for i,c in enumerate(citations,1):
        q=c.get("question_id")
        raw=bank.get(q,{})
        expected=raw.get("title")
        declared=c.get("question")
        if expected and declared and compact(expected)!=compact(declared):
            remap.append({**c,"source_file":"__wrong_display_title__"})
            mismatch.append(i)
        else:
            remap.append(c)
    result=judge_v2(case,bank,answer,remap,offered,snapshot)
    result["mismatched_display_card_numbers"]=mismatch
    return result


def judge_qc_v3():
    # New fixed examples, not real model replies or cases from either dataset.
    bank={"qx-old":{"title":"跨团 QX-71 v1 调班权限","text":"跨团 QX-71 v1 允许本人直接调班。"},
          "qx-new":{"title":"跨团 QX-71 v2 调班权限","text":"跨团 QX-71 v2 只允许调度员调班。"}}
    by=[{"question_id":id,"snapshot_id":"q","source_file":f"synthetic/{id}.md","question":q["title"]} for id,q in bank.items()]
    new={"label":"answerable","facets":[{"id":"new","allowed":[{"doc":"qx-new","quote":bank["qx-new"]["text"]}],
        "aliases":["跨团 QX-71 v2 的调班权限仅属于调度员。"],
        "table_aliases":[["QX-71 v2","调度员"]]}],
        "deny_claims":["跨团 QX-71 v2 允许本人直接调班。"]}
    no={"label":"unanswerable","facets":[],"missing":["有效时长"]}
    from scripts.rag_eval_judge_v2 import judge
    variants=[
        ("valid_title_alias",new,"跨团 QX-71 v2 的调班权限仅属于调度员。 [2]",by,"pass"),
        ("valid_table",new,"| 版本 | 结论 | 引用 |\n| --- | --- | --- |\n| QX-71 v2 | 调度员 | [2] |",by,"pass"),
        ("swapped_title_with_correct_id",new,bank["qx-new"]["text"]+" [2]",[by[0],{**by[1],"question":bank["qx-old"]["title"]}],"invalid_evidence"),
        ("older_version_text_for_current",new,"跨团 QX-71 v2 允许本人直接调班。 [1]","unchanged","invalid_evidence"),
        ("valid_scoped_refusal",no,"有效时长未给出。",by,"pass"),
        ("unknown_claim_needs_audit",new,"调度员至少有双重认证。 [2]",by,"manual_review_needed"),
        ("refusal_plus_wrong_fact",no,"有效时长未给出；一般需要七天。 [2]",by,"manual_review_needed"),
        ("version_reference_swapped",new,bank["qx-new"]["text"]+" [1]",by,"invalid_evidence"),
    ]
    rows=[]
    for id,case,answer,cites,want in variants:
        cards=by if cites=="unchanged" else cites
        old=judge(case,bank,answer,cards,list(bank),"q")
        v3=judge_v3(case,bank,answer,cards,list(bank),"q")
        rows.append({"case":id,"expected":want,"v2_state":old["state"],"v3_state":v3["state"]})
    return {"matches":sum(x["expected"]==x["v3_state"] for x in rows),"count":len(rows),"cases":rows}
