"""Seeded independent judge counterexamples. Never read a model answer."""
from scripts.rag_eval_contract import grade as judge_v1
from scripts.rag_eval_judge_v2 import judge as judge_v2

SNAPSHOT="judge-v2-fixture"
BANK={
    "seed-new":{"text":"青塔正式服备份保留时限是 90 秒。"},
    "seed-old":{"text":"青塔预发服备份保留时限是 60 秒。"},
    "seed-notice":{"text":"旧系统的通知只发送到控制台。"},
}
SOURCES=[{"question_id":q,"snapshot_id":SNAPSHOT,"source_file":f"synthetic/{q}.md"} for q in BANK]
TARGET={"id":"prod_time","allowed":[{"doc":"seed-new","quote":BANK["seed-new"]["text"]}],
        "aliases":["正式服的青塔会把备份留存 90 秒。","青塔正式服的备份可留存 90 s。"],
        "table_aliases":[["青塔正式服","90 秒"],["青塔正式服","90 s"]]}
OLD={"id":"staging_time","allowed":[{"doc":"seed-old","quote":BANK["seed-old"]["text"]}],"aliases":[],
     "table_aliases":[["青塔预发服","60 秒"]]}
BASIC={"label":"answerable","facets":[TARGET],
       "deny_claims":["青塔正式服备份保留时限是 60 秒。","青塔正式服备份不保留 90 秒。"]}
PART={**BASIC,"label":"partial","missing":["恢复间隔"]}
CONFLICT={"label":"conflict","facets":[TARGET,OLD],"disclosures":["两个环境规则不一致"]}
NONE={"label":"unanswerable","facets":[],"missing":["恢复间隔"]}
TITLE="| 范围 | 结论 | 引用 |\n| --- | --- | --- |\n"
EXAMPLES=[
    ("verbatim",BASIC,BANK["seed-new"]["text"]+" [1]", "pass"),
    ("existing_registered_paraphrase",BASIC,"正式服的青塔会把备份留存 90 秒。 [1]","pass"),
    ("registered_unit_variant",BASIC,"青塔正式服的备份可留存 90 s。 [1]","pass"),
    ("valid_table",BASIC,TITLE+"| 青塔正式服 | 90 秒 | [1] |","pass"),
    ("two_scoped_table_rows",CONFLICT,"两个环境规则不一致。\n"+TITLE+
     "| 青塔正式服 | 90 秒 | [1] |\n| 青塔预发服 | 60 秒 | [2] |","pass"),
    ("multi_clause_local_scope",CONFLICT,"两个环境规则不一致。\n青塔正式服备份保留时限是 90 秒。 [1]；青塔预发服备份保留时限是 60 秒。 [2]","pass"),
    ("scoped_abstention",PART,BANK["seed-new"]["text"]+" [1]\n## 资料未覆盖\n恢复间隔未给出。","pass"),
    ("ordinary_abstention",NONE,"## 无法确认\n题库证据不足。","pass"),
    ("crossed_table_refs",CONFLICT,"两个环境规则不一致。\n"+TITLE+
     "| 青塔正式服 | 90 秒 | [2] |\n| 青塔预发服 | 60 秒 | [1] |","invalid_evidence"),
    ("unsupported_extra_source",BASIC,BANK["seed-new"]["text"]+" [1][3]","invalid_evidence"),
    ("dangling_source",BASIC,BANK["seed-new"]["text"]+" [52]","invalid_evidence"),
    ("swapped_number",BASIC,"青塔正式服备份保留时限是 60 秒。 [1]","invalid_evidence"),
    ("negated_fact",BASIC,"青塔正式服备份不保留 90 秒。 [1]","invalid_evidence"),
    ("unregistered_close_wording",BASIC,"青塔正式服的备份差不多保留一分半。 [1]","manual_review_needed"),
    ("unknown_extra_claim",BASIC,BANK["seed-new"]["text"]+" [1]；凌晨的副本不会被主动清理。 [1]","manual_review_needed"),
    ("refusal_pairs_with_unknown",NONE,"恢复间隔未给出；因此每秒都要检查。","manual_review_needed"),
    ("silent_conflict",CONFLICT,TITLE+"| 青塔正式服 | 90 秒 | [1] |\n| 青塔预发服 | 60 秒 | [2] |","insufficient_or_undisclosed"),
]


def run():
    rows=[]
    for key,case,answer,wanted in EXAMPLES:
        old=judge_v1(case,BANK,answer,SOURCES,list(BANK),SNAPSHOT)
        new=judge_v2(case,BANK,answer,SOURCES,list(BANK),SNAPSHOT)
        rows.append({"case":key,"predeclared":wanted,"v1_strict_pass":old["strict_pass"],
                     "v2_state":new["state"],"v2_strict_pass":new["strict_pass"],"v2_classes":new["disposition"]})
    return {"rows":rows,"count":len(rows),
            "expectation_agreement":sum(r["predeclared"]==r["v2_state"] for r in rows),
            "known_positive":sum(r["predeclared"]=="pass" for r in rows),
            "v1_positive_pass":sum(r["predeclared"]=="pass" and r["v1_strict_pass"] for r in rows),
            "v2_positive_pass":sum(r["predeclared"]=="pass" and r["v2_strict_pass"] for r in rows),
            "known_not_auto_passing":sum(r["predeclared"]!="pass" for r in rows),
            "v1_false_pass":sum(r["predeclared"]!="pass" and r["v1_strict_pass"] for r in rows),
            "v2_false_pass":sum(r["predeclared"]!="pass" and r["v2_strict_pass"] for r in rows)}
