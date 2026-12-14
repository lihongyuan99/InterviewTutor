"""Ten v3 optimization regressions and controls; no gateway requests."""
import pytest
from scripts import eval_rag_v3 as a
from scripts.rag_eval_policy_v3 import asks,coverage,scope,execute,screen,sensitivity
from scripts.rag_eval_checks_v3 import judge_qc_v3,split_integrity,pair


def d(id,title,text=""):
    return {"id":id,"title":title,"text":text}


def c(*ids,status="completed",em_ms=None):
    return {"status":status,"rank":[{"id":x,"score":.8} for x in ids],"observed_embedding_ms":em_ms}


def test_round1_nonempty_keyword_can_leave_a_whole_facet_unanswered():
    q="松版 SB-41 候补签名规则；断开后重连什么时候？"
    bank={"sig":d("sig","松版 SB-41 候补签名规则"),"repair":d("repair","松版 SB-41 断开后重连时间")}
    k,v=c("sig"),c("sig","repair",em_ms=5)
    assert [x["id"] for x in a.simple_backfill(k,v)["rank"]]==["sig"]
    ans=execute(q,bank,k,lambda:v)
    assert ans["vector_fired"] and ans["gate"]["uncovered_parts"]==[1]
    assert [x["id"] for x in ans["rank"]]==["sig","repair"]


def test_round2_natural_comma_question_is_a_facet_but_quit_scope_directive_is_not():
    assert len(asks("木钟 MZ-41 v4 宽限时间是多少，生效范围又是什么？"))==2
    assert len(asks("木钟 MZ-41 宽限时间；不要看 MZ-14"))==1
    assert len(asks("木钟 MZ-41 休眠多久；另外如何自动唤醒？"))==2


def test_round3_wrong_transposed_identifier_must_not_fill_exact_target():
    q=scope("茶叶 CY-31 等多久？不要看 CY-13。")
    bank={"ok":d("ok","茶叶 CY-31 等待时间"),"wrong":d("wrong","茶叶 CY-13 等待时间")}
    assert [x["id"] for x in screen(c("wrong","ok")["rank"],bank,q)[0]]==["ok"]
    assert scope("茶叶 CY-31 和 CY-13 要比等待时间").entities=={"cy-31","cy-13"}


def test_round4_requested_version_and_environment_are_not_fuzzy_and_omitted_is_not_latest():
    b={"ok":d("ok","CY-31 v4 正式环境"),"bad":d("bad","CY-31 v3 预发环境"),"unk":d("unk","CY-31 说明")}
    out,unknown,wrong=screen(c("ok","bad","unk")["rank"],b,scope("CY-31 v4 正式环境，预发环境的不要"))
    assert [r["id"] for r in out]==["ok","unk"]
    assert wrong==[{"id":"bad","because":["version","environment"]}]
    assert unknown==[{"id":"unk","unknown":["version","environment"]}]
    assert len(screen(c("ok","bad")["rank"],b,scope("CY-31 怎么用"))[0])==2


def test_round4_requested_two_versions_keep_both_and_missing_one_activates_gate():
    bank={"v1":d("v1","CY-31 v1 导出许可"),"v2":d("v2","CY-31 v2 导出许可")}
    result=execute("CY-31 v1 和 v2 导出许可有何区别",bank,c("v1"),lambda:c("v1","v2"))
    assert result["vector_fired"] and result["gate"]["uncovered_scope_axes"]==["version"]
    assert [x["id"] for x in result["rank"]]==["v1","v2"]


def test_round5_vector_fault_is_degraded_not_a_clean_abstention():
    bank={"safe":d("safe","CY-31 导出许可")}
    failed=lambda:c(status="embedding_timeout",em_ms=15)
    partial=execute("CY-31 导出许可；删除频率是多久？",bank,c("safe"),failed)
    assert partial["status"]=="degraded" and partial["operational"]=="embedding_timeout" and partial["rank"]
    empty=execute("没有材料",bank,c(),failed)
    assert empty["status"]=="error" and not empty["rank"]
    assert execute("没有材料",bank,c(),lambda:c())["status"]=="completed"


def test_round6_gate_call_and_latency_source_do_not_fill_missing_provider_facts():
    calls=[]
    def emit():
        calls.append(1);return c("ok",em_ms=7)
    bank={"ok":d("ok","CY-31 导出许可")}
    a=execute("CY-31 导出许可",bank,c("ok"),emit)
    assert not calls and not a["vector_fired"] and a["observed_embedding_ms"] is None
    b=execute("CY-31 导出许可",bank,c(),emit)
    assert len(calls)==1 and b["vector_fired"] and b["observed_embedding_ms"]==7
    assert b["observed_total_ms"] is None and b["policy_branch_ms"]>=0


def test_round7_filter_dense_before_the_two_addition_cap_and_can_replace_weak_tail():
    bank={k:d(k,"CY-31 导出许可") for k in ("a","b","c","d")}
    bank.update(w1=d("w1","CY-13 过期多久"),w2=d("w2","CY-12 过期多久"),exp=d("exp","CY-31 过期多久"))
    result=execute("CY-31 导出许可；过期多久",bank,c("a","b","c","d"),lambda:c("w1","w2","exp"))
    assert result["replaced_tail_source"]=="d" and result["fresh_dense_documents"]==1
    assert [x["id"] for x in result["rank"]]==["a","b","c","exp"]
    assert result["remaining_gate"]["uncovered_parts"]==[]
    assert set(sensitivity("CY-31 导出许可",bank,c("a"),c("exp")))=={"0.1","0.2","0.3"}


def test_round8_paired_report_shows_gain_loss_error_and_no_facet_separately():
    def row(n,a_count,b_count,b_status="completed"):
        return {"facet_total":n,"arms":{"a":{"status":"completed","offered_facets":list(range(a_count))},
                "b":{"status":b_status,"offered_facets":list(range(b_count))}}}
    v=pair([row(1,0,1),row(2,2,1),row(0,0,0),row(1,0,0,"degraded")],"a","b")
    assert (v["complete_answerable_pairs"],v["gain_cases"],v["loss_cases"],v["excluded_operational_pairs"])==(2,1,1,1)
    assert v["mean_delta"]==.25 and v["descriptive_resample_95pct"] is None


def test_round9_correct_id_with_incorrect_visible_title_is_invalid_not_plausible():
    q=judge_qc_v3()
    assert q["matches"]==q["count"]==8
    item=next(x for x in q["cases"] if x["case"]=="swapped_title_with_correct_id")
    assert item["v2_state"]=="pass" and item["v3_state"]=="invalid_evidence"


def test_round10_cross_split_normalized_duplicate_is_rejected_even_with_different_id_and_family():
    first=[{"id":"dev","family":"d","query":"CY-31 保留 时长？"}]
    second=[{"id":"hold","family":"h","query":"CY31保留时长"}]
    with pytest.raises(ValueError,match="normalized query duplicate"):
        split_integrity(first,second,[{"text":"x"}],[{"text":"y"}])


def test_default_cli_does_not_connect_or_read_holdout(tmp_path):
    for command in (["baseline"],["final","--synthetic-only"],["baseline","--split","holdout","--synthetic-only","--real-local-qwen"]):
        with pytest.raises(SystemExit) as f:
            a.main([*command,"--out",str(tmp_path/"will-not-write.json")])
        assert f.value.code==2
