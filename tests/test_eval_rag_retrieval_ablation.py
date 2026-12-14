"""Unit regressions for the additive RAG ablation. No live request in these tests."""
import argparse
import asyncio
from types import SimpleNamespace

import pytest

from scripts import eval_rag_retrieval_ablation as a


def test_strict_local_model_response_cardinality_index_dim_and_nonzero():
    vector = [1] + [0] * 1023  # unit-test fixture only; not used by the benchmark
    def packet(data, model=a.EMBED_MODEL):
        return {"model": model, "data": data}
    row={"index":0,"embedding":vector}
    assert a.verified_vectors(packet([row]),1)==[vector]
    for bad in (packet([row],"other"),packet([]),packet([{**row,"index":2}]),
                packet([{**row,"embedding":[0]*1024}]),packet([{**row,"embedding":[float("nan")]*1024}]),
                packet([{**row,"embedding":vector[:-1]}]),packet([{**row,"index":False}])):
        with pytest.raises(a.EmbeddingUnavailable):
            a.verified_vectors(bad,1)


def test_lane_calls_exact_production_method_without_falling_back_to_keyword():
    calls=[]
    def push(lane):
        def fn(query,**kw): calls.append((lane,query,kw)); return lane
        return fn
    retriever=SimpleNamespace(search_keywords=push("keyword"),_search_embedding=push("vector"),search=push("hybrid"))
    args=("same sealed query","synthetic",4,.5)
    for lane in a.LANES:
        assert a.rank_lane(lane,retriever,*args)==lane
    assert all(q==args[0] and kw=={"dimension":"synthetic","limit":4,"threshold":.5} for _,q,kw in calls)


def test_non_gold_does_not_count_as_hit_or_empty_index():
    case={"facets":[{"id":"two","allowed":[{"doc":"d1"},{"doc":"d2"}]}]}
    m=a.packed_score(case,["noise","d2"])
    assert m["covered_facets"]==["two"] and m["first_gold_rank"]==2
    assert m["exact_id_hits"]==["d2"] and m["required_ids"]==2 and m["non_gold_candidates"]==1


def test_transport_error_not_counted_as_noanswer_or_no_hits():
    empty={"rank":[],"metrics":a.packed_score({"facets":[]},[]),"status":"completed","total_ms":1,"model_embedding_ms":None}
    bad={"rank":[],"metrics":None,"status":"embedding_timeout","total_ms":25,"model_embedding_ms":25}
    cells=[{"lanes":{"vector":{"first_index_lookup":x,"warm_index_repeat":x}}} for x in (empty,bad)]
    out=a.aggregate(cells,"vector")
    assert out["status_counts"]=={"completed":1,"embedding_timeout":1}
    assert out["unanswerable_successful_queries"]==1 and out["unanswerable_with_candidates"]==0
    assert out["ok_queries"]==1 and out["attempted_queries"]==2


def test_saved_retrieval_tamper_fails_before_any_gateway(tmp_path):
    file=tmp_path/"data.json"
    file.write_text("{}")
    with pytest.raises(ValueError,match="byte identity changed"):
        a.validate_saved(file,"bogus")


def test_identical_context_reuses_without_fake_timings_or_tokens(tmp_path,monkeypatch):
    from scripts import rag_eval_transport
    docs=[{"id":"d1"}]
    cases={"h04":{"id":"h04","label":"synthetic","facets":[]}}
    def cell(ids):
        return {"first_index_lookup":{"rank":[{"id":i,"score":.9} for i in ids]}}
    kept={"h04":{"lanes":{"keyword":cell(["d1"]),"vector":cell(["d1"]),"hybrid":cell([])}}}
    class Fake:
        def __init__(self,**kw): self.request_count=0
    async def fake_one(case,lane,rank,docs,m,s,backend,t):
        backend.request_count += bool(rank)
        return {"status":"completed","actual_provider_model_requests":int(bool(rank)),
                "grade":{"strict_pass":True},"usage":{"output_tokens":1} if rank else None,
                "wire_first_visible_ms":5 if rank else None}
    monkeypatch.setattr(a.base,"make_snapshot",lambda *args:(None,"synthetic",None))
    monkeypatch.setattr(a,"answer_one",fake_one)
    monkeypatch.setattr(rag_eval_transport,"WorkBuddyBackend",Fake)
    out=asyncio.run(a.answers(tmp_path,argparse.Namespace(timeout=1,retrieval_sha256="ok"),(cases,docs,kept)))
    assert out["model_posts"]==1 and len(out["rows"][0]["lanes"])==3
    result=out["rows"][0]["lanes"]["vector"]
    assert result["reused_identical_context_of"]=="keyword" and result["usage"] is None
    assert result["wire_first_visible_ms"] is None and result["actual_provider_model_requests"]==0


def test_two_explicit_modes_do_not_interchange(tmp_path):
    path=str(tmp_path/"not_written.json")
    illegal=[("retrieval",["--synthetic-only"]),("retrieval",["--real-local-qwen","--allow-live","--synthetic-only"]),
             ("answers",["--synthetic-only"]),("answers",["--real-local-qwen","--allow-live","--synthetic-only"])]
    for mode,params in illegal:
        with pytest.raises(SystemExit) as error:
            a.main([mode,"--out",path,*params])
        assert error.value.code==2
