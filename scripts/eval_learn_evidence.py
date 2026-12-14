"""Opt-in local-only reference-coverage check, not a generative quality benchmark.

Run from the repository using its Python env:
    python scripts/eval_learn_evidence.py --snapshot bundled --repeats 4

For a retained active release, use its exact ID instead of 'bundled'. Both
arms use the same read-only question snapshot and real SQLite keyword lane
with embedding deliberately unavailable. No user data or provider traffic.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
from pathlib import Path
import statistics
import sys
import time

# Block network in the evaluation process even when a project config points
# at a real provider. Connection refused against the dummy local port takes
# the exact supported keyword-fallback path in both arms.
os.environ["KNOWLEDGE_EMBEDDING_BASE_URL"] = "http://127.0.0.1:9/v1"
os.environ["NO_PROXY"] = "127.0.0.1,localhost"
def no_external_network(event, args):
    if event == "socket.connect" and isinstance(args[1], tuple) and args[1][:2] != ("127.0.0.1", 9):
        raise AssertionError("Network disabled for local eval")
sys.addaudithook(no_external_network)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.interview import learn, learn_evidence as ev
from app.knowledge.repository import KnowledgeRepository

# Human-authored public engineering reference checklist; a passed phrase is
# only evidence coverage. It does not certify that a model's prose is true.
CASES = (
    ("direct_lexical", "BM25 是什么？", (("bm25", "关键词", "词频", "文本"),)),
    ("graph_direct", "GraphRAG 是什么？", (("graphrag", "图谱", "实体", "关联"),)),
    ("memory_direct", "请解释三层记忆机制。", (("三层", "长期记忆", "短期记忆", "向量"),)),
    ("split_direct", "RAG 文档分块有什么策略？", (("分块", "语义", "句子", "overlap"),)),
    ("compare_same_area", "BM25 与 GraphRAG 有何区别？",
     (("bm25", "关键词", "词频", "文本"), ("graphrag", "图谱", "实体", "关联"))),
    ("compare_two_areas", "分别说明 GraphRAG；三层记忆机制。",
     (("graphrag", "图谱", "实体", "关联"), ("三层", "长期记忆", "短期记忆", "向量"))),
    ("compare_techniques", "向量检索与 BM25 有何区别？",
     (("向量检索", "语义", "相似", "embedding"), ("bm25", "关键词", "词频", "文本"))),
    ("compare_partial", "BM25 与 ZX-GLOW-9417 有何区别？",
     (("bm25", "关键词", "词频", "文本"), ("zx-glow-9417", "不应存在"))),
    ("out_of_scope", "蓝砂时间邮局 ZX-GLOW-9417 有何用途？", (("zx-glow-9417", "不应存在"),)),
    ("ambiguous", "它们各自有什么区别？", (("未说明对象", "不应存在"),)),
)


def baseline(query: str, snapshot: str):
    rows, _ = learn._retrieve_for_stream(query, None, snapshot)
    hits = []
    for row in rows:
        item = learn.get_question(row.question_id, snapshot_id=snapshot)
        if item:
            excerpts = tuple(text[:840] for text in (item.expert_answer, item.gap_analysis) if text.strip())
            hits.append(ev.Evidence(item.id, snapshot, item.question, item.dimension, item.dimension_label,
                                    item.source_file, excerpts, row.score))
    return hits


def matched(sources, reference):
    name, *proof = reference
    for source in sources:
        prose = ev.normalized(" ".join(source.excerpts))
        if ev._has_anchor(prose, name) and any(ev._has_anchor(prose, token) for token in proof):
            return True
    return False


def p95(samples):
    return round(sorted(samples)[max(0, math.ceil(.95 * len(samples)) - 1)], 2)


async def evaluate(snapshot, repeats):
    repo = KnowledgeRepository(snapshot_id=snapshot)
    count = repo.count()
    repo.close()
    results = []
    baseline_samples, focused_samples = [], []
    # Warm the snapshot index, tokenizer and read-only SQLite connection paths;
    # warmup does not count towards either arm's timings.
    baseline(CASES[0][1], snapshot)
    await ev.collect(CASES[0][1], None, snapshot, None)
    for case, query, refs in CASES:
        runs = []
        for repeat in range(repeats):
            arms = ("baseline", "focused") if repeat % 2 == 0 else ("focused", "baseline")
            observed = {}
            for arm in arms:
                start = time.perf_counter()
                if arm == "baseline":
                    sources = await asyncio.to_thread(baseline, query, snapshot)
                    observed["baseline"] = {"hits": sum(matched(sources, ref) for ref in refs),
                                             "rounds": 1, "would_call_answer_model": bool(sources)}
                    baseline_samples.append((time.perf_counter()-start)*1000)
                else:
                    run = await ev.collect(query, None, snapshot, None)
                    # Count only sources eligible to establish a claim under the actual gate.
                    sources = [item for item in run.sources if any(ev.covers(item, f) for f in run.plan.facets)]
                    observed["focused"] = {"hits": sum(matched(sources, ref) for ref in refs),
                                            "rounds": run.rounds, "would_call_answer_model": bool(sources)}
                    focused_samples.append((time.perf_counter()-start)*1000)
            runs.append(observed)
        assert all(row == runs[0] for row in runs), f"non-deterministic evidence result: {case}"
        results.append({"case": case, "query": query, "reference_aspects": len(refs), **runs[0]})
    detail = {}
    for name, timings in (("baseline", baseline_samples), ("focused", focused_samples)):
        detail[name] = {
            "reference_aspects_with_passages": sum(row[name]["hits"] for row in results),
            "answerable_reference_total": sum(1 for _, _, refs in CASES for ref in refs if "不应存在" not in ref),
            "unsupported_queries_no_model_call": sum(not row[name]["would_call_answer_model"] for row in results[-2:]),
            "unsupported_queries": 2,
            "queries_using_second_round": sum(row[name]["rounds"] == 2 for row in results),
            "would_call_answer_model": sum(row[name]["would_call_answer_model"] for row in results),
            "planner_model_calls": 0, "actual_model_calls": 0,
            "retrieval_only_median_ms": round(statistics.median(timings), 2),
            "retrieval_only_p95_ms": p95(timings),
        }
    return {"snapshot": snapshot, "question_count": count, "repeats": repeats,
            "evaluation_scope": "real SQLite retrieval; lexical support checklist; no generated quality or provider latency",
            "totals": detail, "cases": results}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--snapshot", required=True)
    cli.add_argument("--repeats", default=5, type=int)
    args = cli.parse_args()
    if not 1 <= args.repeats <= 30:
        cli.error("--repeats must be between 1 and 30")
    print(json.dumps(asyncio.run(evaluate(args.snapshot, args.repeats)), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
