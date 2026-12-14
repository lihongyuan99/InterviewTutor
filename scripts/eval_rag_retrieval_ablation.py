"""Pinned synthetic RAG retrieval ablation against existing local oMLX.

No real service is touched without explicit CLI switches. No production files/state
are read or changed; the only model inputs are from the sealed synthetic suite.
"""
from __future__ import annotations

import argparse
import asyncio
from itertools import permutations
import json
from math import isfinite
import os
from pathlib import Path
import sqlite3
import statistics
import sys
import tempfile
from time import perf_counter
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import eval_rag_three_arm as base
from scripts.rag_eval_contract import digest, doc_coverage, load_suite, require, sha_bytes

LANES = ("keyword", "vector", "hybrid")
ORDERS = tuple(permutations(LANES))
EMBED_MODEL = "Qwen3-Embedding-0.6B-4bit-DWQ"
ORIGIN = "http://127.0.0.1:8000"
EMBED_DIM = 1024
CASE_IDS = ("h04", "h05", "h06", "h07")
OUTPUT_BUDGET = 4800
EXPECTED_K = 4
EXPECTED_THRESHOLD = .5


class EmbeddingUnavailable(RuntimeError):
    """Operational failure distinct from an empty retrieval result."""


def elapsed(start):
    return round((perf_counter()-start)*1000, 2)


def sandbox(scratch, mode):
    old_home = Path.home()
    denied = tuple((ROOT / p).resolve() for p in (".env", "memory", "data/knowledge_runtime", "data/knowledge.db",
                                                  "data/user_uploads", "data/workspace")) + (
        (old_home / ".config/magpie").resolve(), (old_home / ".omlx").resolve(),
    )
    os.chdir(scratch)
    for key in ("HOME", "USERPROFILE", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "TMPDIR"):
        os.environ[key] = str(scratch)
    for name in tuple(os.environ):
        if "API_KEY" in name or "TOKEN" in name or name.endswith("_PROXY"):
            os.environ.pop(name, None)
    os.environ.update(KNOWLEDGE_SYNC_ENABLED="false", KNOWLEDGE_DB_PATH=str(scratch/"not-bundled.db"),
                      KNOWLEDGE_SYNC_RUNTIME_DIR=str(scratch/"runtime"), KNOWLEDGE_MANIFEST_PATH=str(scratch/"not-manifest.json"),
                      RAG_ENABLED="false", MAGPIE_WEB_SEARCH_ENABLED="false", CHAT_BACKGROUND_MAINTENANCE="false")
    allowed_port = 8000 if mode == "retrieval" else 3425
    def guard(event, args):
        if event in {"socket.connect", "socket.getaddrinfo"}:
            addr = args[-1] if event == "socket.connect" else args[:2]
            if not isinstance(addr, tuple) or addr[:2] != ("127.0.0.1", allowed_port):
                raise PermissionError("isolated RAG ablation blocked network")
        elif event in {"open", "sqlite3.connect"} and isinstance(args[0], (str, os.PathLike, bytes)):
            path = Path(os.fsdecode(args[0])).absolute()
            if any(path == d or d in path.parents for d in denied):
                raise PermissionError("isolated RAG ablation blocked private path")
    sys.addaudithook(guard)


class LocalQwen:
    """Same query/document payload as the product; stricter response and destination validation."""
    def __init__(self, timeout=20):
        import requests
        self.session = requests.Session()
        self.session.trust_env = False
        self.timeout = timeout
        self.posts = 0
        self.last_embedding_ms = None
        self.last_embed_outcome = None

    def close(self):
        self.session.close()

    def _json(self, method, path, **kw):
        import requests
        try:
            resp = self.session.request(method, ORIGIN + path, allow_redirects=False,
                                        timeout=(3, self.timeout), **kw)
            if resp.status_code != 200:
                raise EmbeddingUnavailable(f"embedding_http_{resp.status_code}")
            data = resp.json()
            if not isinstance(data, dict):
                raise EmbeddingUnavailable("embedding_not_an_object")
            return data
        except requests.Timeout as exc:
            raise EmbeddingUnavailable("embedding_timeout") from exc
        except (requests.RequestException, ValueError) as exc:
            raise EmbeddingUnavailable("embedding_transport_or_json") from exc

    def verify(self):
        data = self._json("GET", "/v1/models").get("data")
        require(isinstance(data,list), "local embedding catalog invalid")
        matches = [x for x in data if isinstance(x,dict) and x.get("id")==EMBED_MODEL and x.get("owned_by")=="omlx"]
        if len(matches)!=1:
            raise EmbeddingUnavailable("embedding_exact_omlx_model_not_found")

    def embed(self, texts):
        require(isinstance(texts,list) and 1 <= len(texts) <= 32 and all(
            isinstance(t,str) and 0<len(t)<=4000 for t in texts), "not a bounded sealed embedding payload")
        ts = perf_counter()
        self.posts += 1
        self.last_embed_outcome = None
        try:
            packet = self._json("POST","/v1/embeddings",json={"model":EMBED_MODEL,"input":texts})
            vectors = verified_vectors(packet,len(texts))
            self.last_embed_outcome = "embedded"
            return vectors
        except EmbeddingUnavailable as exc:
            self.last_embed_outcome = str(exc)
            raise
        finally:
            self.last_embedding_ms = elapsed(ts)

    def embed_query(self, query):
        return self.embed([query])[0]


def verified_vectors(packet, n):
    if packet.get("model") != EMBED_MODEL:
        raise EmbeddingUnavailable("embedding_wrong_returned_model")
    data = packet.get("data")
    if not isinstance(data,list) or len(data)!=n or any(
       not isinstance(row,dict) or type(row.get("index")) is not int for row in data):
        raise EmbeddingUnavailable("embedding_cardinality")
    sorted_data=sorted(data,key=lambda d:d["index"])
    vectors=[]
    for index,row in enumerate(sorted_data):
        values=row.get("embedding")
        if row["index"]!=index or not isinstance(values,list) or len(values)!=EMBED_DIM:
            raise EmbeddingUnavailable("embedding_dimensions_or_index")
        if not all(type(v) in (int,float) and isfinite(v) for v in values) or not any(values):
            raise EmbeddingUnavailable("embedding_nonfinite_or_zero")
        vectors.append(values)
    return vectors


def rank_lane(lane, retriever, query, dimension, k, threshold):
    if lane == "keyword":
        return retriever.search_keywords(query, dimension=dimension, limit=k, threshold=threshold)
    if lane == "vector":
        # Pure cosine, still uses the exact production vector index, tie-break and threshold.
        return retriever._search_embedding(query, dimension=dimension, limit=k, threshold=threshold)
    if lane == "hybrid":
        # Actual production fusion, including keyword discount, overlap boost and final threshold.
        return retriever.search(query, dimension=dimension, limit=k, threshold=threshold)
    raise ValueError("unknown lane")


def packed_score(case, ids):
    reference_ids={r["doc"] for f in case["facets"] for r in f["allowed"]}
    exact_hits=[i for i in ids if i in reference_ids]
    facets=doc_coverage(case,ids)
    minimum=next((index for index,item in enumerate(ids,1) if item in reference_ids),None)
    return {"required_ids":len(reference_ids),"exact_id_hits":exact_hits,
            "required_facets":len(case["facets"]),"covered_facets":facets,
            "first_gold_rank":minimum,"non_gold_candidates":len(ids)-len(exact_hits),
            "total_candidates":len(ids),"unanswerable_had_candidates":bool(ids) if not reference_ids else None}


def build_db(scratch, bank, split, client):
    from app.knowledge.indexer import KnowledgeIndexer
    from app.knowledge.repository import KnowledgeRepository
    manager, snap, _ = base.make_snapshot(scratch,bank,split,digest(bank))
    db=manager.resolve(snap).db_path
    repo=KnowledgeRepository(str(db),snapshot_id=snap)
    try:
        questions=[repo.get(d["id"]) for d in bank]
        t0=perf_counter()
        vectors=KnowledgeIndexer(client=client).index_questions(questions)
        duration=elapsed(t0)
        require(set(vectors)=={d["id"] for d in bank},"incomplete synthetic embeddings")
        repo.replace_all(questions,vectors)
        require(repo.count_with_embedding()==len(bank),"embedding rows missing")
        return manager,snap,repo,{"documents":len(bank),"embedded":len(vectors),"embedding_build_ms":duration,
                                "db_initial_sha256":sha_bytes(db.read_bytes()),"bank_content_sha256":digest(bank)}
    except BaseException:
        repo.close()
        raise


def rank_one(lane,retriever,qid_map,case,client,k,threshold):
    status="completed"
    t0=perf_counter()
    first_posts=client.posts
    results=[]
    try:
        results=rank_lane(lane,retriever,case["query"],"synthetic",k,threshold)
        if any(r.snapshot_id!=retriever.repo.snapshot_id or r.question_id not in qid_map for r in results):
            raise ValueError("retriever escaped frozen synthetic scope")
    except EmbeddingUnavailable as exc:
        status=str(exc)
    except sqlite3.DatabaseError:
        status="sqlite_index_error"
    duration=elapsed(t0)
    known=packed_score(case,[r.question_id for r in results]) if status=="completed" else None
    return {"status":status,"rank":[{"id":r.question_id,"score":round(r.score,9)} for r in results],
            "metrics":known,"total_ms":duration,
            "model_embedding_ms":client.last_embedding_ms if client.posts>first_posts else None,
            "model_embedding_posted":client.posts-first_posts}


def aggregate(rows,lane):
    matched=[r["lanes"][lane]["first_index_lookup"] for r in rows]
    ok=[r for r in matched if r["status"]=="completed"]
    q=[r["metrics"] for r in ok]
    timing={}
    for p in ("first_index_lookup","warm_index_repeat"):
        values=[row["lanes"][lane][p] for row in rows if row["lanes"][lane][p]["status"]=="completed"]
        timing[p]={k: {"n":len(v),"median":round(statistics.median(v),2) if v else None}
                   for k in ("total_ms","model_embedding_ms")
                   for v in [[x[k] for x in values if x[k] is not None]]}
    return {"attempted_queries":len(rows),"ok_queries":len(ok),
            "status_counts":{k:sum(r["status"]==k for r in matched) for k in sorted({r["status"] for r in matched})},
            "query_top4_hit_cases":sum(bool(m["exact_id_hits"]) for m in q),
            "answerable_successful_queries":sum(bool(m["required_ids"]) for m in q),
            "exact_id_hits":sum(len(m["exact_id_hits"]) for m in q),
            "relevant_ids_in_successful_queries":sum(m["required_ids"] for m in q),
            "facet_hits":sum(len(m["covered_facets"]) for m in q),
            "required_facets_in_successful_queries":sum(m["required_facets"] for m in q),
            "non_gold_candidates":sum(m["non_gold_candidates"] for m in q),"total_candidates":sum(m["total_candidates"] for m in q),
            "unanswerable_with_candidates":sum(m["unanswerable_had_candidates"] is True for m in q),
            "unanswerable_successful_queries":sum(m["unanswerable_had_candidates"] is not None for m in q),
            "mrr_at_k_answerable_successful":round(sum(1/m["first_gold_rank"] if m["first_gold_rank"] else 0
                    for m in q if m["required_ids"])/sum(bool(m["required_ids"]) for m in q),4) if any(m["required_ids"] for m in q) else None,
            "rank_agreement_first_vs_warm":sum(
                r["lanes"][lane]["first_index_lookup"]["status"]=="completed"
                and r["lanes"][lane]["warm_index_repeat"]["status"]=="completed"
                and [d["id"] for d in r["lanes"][lane]["first_index_lookup"]["rank"]]
                == [d["id"] for d in r["lanes"][lane]["warm_index_repeat"]["rank"]] for r in rows),
            "timing":timing}


def ordered_contexts(row):
    return {lane:tuple(i["id"] for i in row["lanes"][lane]["first_index_lookup"]["rank"]) for lane in LANES}


def retrieval(scratch):
    from app.interview import learn
    from app.knowledge.retriever import KnowledgeRetriever
    from app.knowledge import search_index
    require(learn._TOP_K==EXPECTED_K and learn._SIMILARITY_THRESHOLD==EXPECTED_THRESHOLD,"product top-K/threshold drifted")
    client=LocalQwen()
    report={"version":1,"embedding":{"origin":"local_omlx","model":EMBED_MODEL,"dimension":EMBED_DIM},
            "k":EXPECTED_K,"threshold":EXPECTED_THRESHOLD,"embedding_posts":0,"splits":{}}
    try:
        client.verify()
        for split in ("dev","holdout"):
            cases,docs,seal=load_suite(split)
            manager,snap,repo,manifest=build_db(scratch,docs,split,client)
            manifest["snapshot"]=snap
            public={d["id"]:d for d in docs}
            try:
                r=KnowledgeRetriever(repository=repo,client=client)
                rows=[]
                for ix,case in enumerate(cases):
                    order=ORDERS[ix%len(ORDERS)]
                    result={"case":case["id"],"label":case["label"],"order":order,"lanes":{a:{} for a in LANES}}
                    for lane in order:
                        with search_index._index_lock:
                            search_index._indexes.clear()  # subprocess's synthetic lazy FTS/vector index only
                        result["lanes"][lane]["first_index_lookup"]=rank_one(lane,r,public,case,client,EXPECTED_K,EXPECTED_THRESHOLD)
                    for lane in reversed(order):
                        result["lanes"][lane]["warm_index_repeat"]=rank_one(lane,r,public,case,client,EXPECTED_K,EXPECTED_THRESHOLD)
                    contexts=ordered_contexts(result)
                    result["unique_ranked_contexts"] = len(set(contexts.values()))
                    rows.append(result)
                require(sha_bytes(manager.resolve(snap).db_path.read_bytes())==manifest["db_initial_sha256"],"synthetic ablation bank mutated")
            finally:
                repo.close()
            report["splits"][split]={"manifest":manifest,"sha256":{k:v for k,v in seal["sha256"].items() if k.startswith(split)},
                                      "rows":rows,"summary":{lane:aggregate(rows,lane) for lane in LANES}}
    except (EmbeddingUnavailable,ValueError) as exc:
        report["stopped_before_full_retrieval"] = str(exc)
    finally:
        report["embedding_posts"]=client.posts
        client.close()
    return report

def manifest():
    files=("scripts/eval_rag_retrieval_ablation.py","scripts/eval_rag_three_arm.py","scripts/rag_eval_contract.py",
           "scripts/rag_eval_transport.py","app/knowledge/retriever.py","app/knowledge/search_index.py",
           "app/knowledge/indexer.py","app/core/embedding_client.py","app/interview/learn.py")
    return {"paths_sha256":{f:sha_bytes((ROOT/f).read_bytes()) for f in files},
            "versions":base.code_manifest()["dependencies"],"python":".".join(map(str,sys.version_info[:3])),
            "sqlite":sqlite3.sqlite_version,"tokenizer":base.code_manifest()["keyword_tokenizer"]}


def validate_saved(path, expected):
    raw=path.read_bytes()
    require(sha_bytes(raw)==expected,"benchmark report byte identity changed")
    rep=json.loads(raw)
    require(rep["version"]==1 and rep["k"]==EXPECTED_K and rep["threshold"]==EXPECTED_THRESHOLD
            and rep["embedding"]=={"origin":"local_omlx","model":EMBED_MODEL,"dimension":EMBED_DIM}
            and rep["embedding_posts"]>0 and "stopped_before_full_retrieval" not in rep,"retrieval not fully real/complete")
    require(rep["code_manifest"]==manifest(),"source/dependency drift since retrieval")
    cases,bank,seal=load_suite("holdout")
    fold=rep["splits"]["holdout"]
    require(fold["manifest"]["bank_content_sha256"]==digest(bank)
            and fold["sha256"]=={k:v for k,v in seal["sha256"].items() if k.startswith("holdout")},
            "frozen query/bank changed")
    kept={r["case"]:r for r in fold["rows"] if r["case"] in CASE_IDS}
    require(tuple(kept)==CASE_IDS,"required benchmark cases are missing")
    known_ids={d["id"] for d in bank}
    for row in kept.values():
        for lane in LANES:
            cell=row["lanes"][lane]["first_index_lookup"]
            warm=row["lanes"][lane]["warm_index_repeat"]
            rank=cell["rank"]
            require(cell["status"]=="completed" and warm["status"]=="completed" and len(rank)<=EXPECTED_K
                    and all(x["id"] in known_ids and isinstance(x["score"],(int,float)) and isfinite(x["score"])
                            for x in rank) and len({x["id"] for x in rank})==len(rank)
                    and [i["id"] for i in rank]==[i["id"] for i in warm["rank"]],
                    "unavailable, unstable or untrusted first/warm retrieval")
    return {c["id"]:c for c in cases if c["id"] in CASE_IDS},bank,kept


async def answer_one(case, lane, rank, docs, manager, snap, backend, timeout):
    from app.interview import learn
    from app.knowledge.schema import SearchResult
    def saved_retrieval(query,dimension,snapshot,source):
        require((query,dimension,snapshot,source)==(case["query"],"synthetic",snap,None),"answer path escaped original scope")
        return [SearchResult(question_id=x["id"], score=x["score"], dimension="synthetic",
                             source_file=f"synthetic/{x['id']}.md", snapshot_id=snap) for x in rank],False
    before=backend.request_count
    with patch.object(learn,"_retrieve_for_stream",saved_retrieval):
        result=await base.run_arm(case,"actual",docs,manager,snap,OUTPUT_BUDGET,timeout,backend)
    result.update(lane=lane,embedding_queries_during_generation=0,
                  retrieval_calls=0,keyword_fallback=None,
                  returned_model=backend.last_model if backend.request_count>before else None)
    return result


async def answers(scratch,args,prepared):
    from scripts.rag_eval_transport import WorkBuddyBackend
    cases,bank,kept=prepared
    manager,snap,_=base.make_snapshot(scratch,bank,"holdout",digest(bank))
    docs={q["id"]:q for q in bank}
    backend=WorkBuddyBackend(allow_live=True,synthetic_only=True,max_requests=12,timeout_s=args.timeout)
    rows=[]
    stop=None
    for ix,case in enumerate(cases.values()):
        order=ORDERS[(ix+1)%len(ORDERS)]
        row={"case":case["id"],"label":case["label"],"order":order,"lanes":{}}
        contexts=ordered_contexts(kept[case["id"]])
        seen={}
        for lane in order:
            fingerprint=contexts[lane]
            if fingerprint in seen:
                first=seen[fingerprint]
                # Exact same ordered excerpts + same prompt means reuse is an
                # identical answer, NOT an independent run or latency/usage sample.
                original=row["lanes"][first]
                result={**original,"lane":lane,"actual_provider_model_requests":0,"answer_dispatches":0,
                        "first_visible_event_ms":None,"total_event_ms":None,"wire_first_visible_ms":None,
                        "wire_total_ms":None,"usage":None,"returned_model":None,"reused_identical_context_of":first}
            else:
                seen[fingerprint]=lane
                rank=kept[case["id"]]["lanes"][lane]["first_index_lookup"]["rank"]
                result=await answer_one(case,lane,rank,docs,manager,snap,backend,args.timeout)
                result["reused_identical_context_of"]=None
            row["lanes"][lane]=result
            if result["status"]!="completed":
                stop={"case":case["id"],"lane":lane,"status":result["status"]}
                break
        rows.append(row)
        if stop:
            break
    return {"version":1,"retrieval_file_sha256":args.retrieval_sha256,
            "cases_declared_before_retrieval":CASE_IDS,"snapshot":snap,"model":"workbuddy/deepseek-v4.1-flash",
            "answer_temp":.3,"answer_max_tokens":512,"context_chars":OUTPUT_BUDGET,"timeout_s":args.timeout,
            "model_post_cap":12,"model_posts":backend.request_count,"stop":stop,"rows":rows,
            "scores_are_literal_automated_gold_not_semantic_verification":True}


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("retrieval","answers"))
    p.add_argument("--real-local-qwen",action="store_true")
    p.add_argument("--allow-live",action="store_true")
    p.add_argument("--synthetic-only",action="store_true")
    p.add_argument("--retrieval-json",type=Path)
    p.add_argument("--retrieval-sha256")
    p.add_argument("--timeout",type=float,default=42)
    p.add_argument("--out",type=Path,required=True)
    args=p.parse_args(argv)
    output=args.out.resolve()
    if output.suffix!=".json" or output.exists() or (ROOT/"data") in output.parents:
        p.error("output must be a new .json outside fixture and state folders")
    if args.mode=="retrieval":
        if not args.real_local_qwen or not args.synthetic_only or args.allow_live:
            p.error("embedding mode requires --real-local-qwen --synthetic-only, no LLM opt-in")
    elif not (args.allow_live and args.synthetic_only and args.retrieval_json and args.retrieval_sha256
              and 0<args.timeout<=45 and not args.real_local_qwen):
        p.error("answers require --allow-live --synthetic-only with the exact completed retrieval JSON and digest")
    with tempfile.TemporaryDirectory(prefix="interviewtutor-rag-ablation-") as tmp:
        scratch=Path(tmp)
        prepared=validate_saved(args.retrieval_json.resolve(),args.retrieval_sha256) if args.mode=="answers" else None
        sandbox(scratch,args.mode)
        result=retrieval(scratch) if args.mode=="retrieval" else asyncio.run(answers(scratch,args,prepared))
        result["code_manifest"]=manifest()
        with output.open("x",encoding="utf-8") as out:
            json.dump(result,out,ensure_ascii=False,indent=2)
            out.write("\n")
    return 2 if result.get("stopped_before_full_retrieval") or result.get("stop") else 0


if __name__=="__main__":
    raise SystemExit(main())
