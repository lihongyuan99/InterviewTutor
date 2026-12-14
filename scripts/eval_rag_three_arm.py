"""Run a sealed synthetic three-arm RAG eval. Offline replay is the default."""
from __future__ import annotations

import argparse
import asyncio
import importlib.metadata
import json
import logging
import os
from pathlib import Path
import sqlite3
import statistics
import sys
import tempfile
from typing import Any
from math import ceil
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.rag_eval_contract import (
    ARMS, FIXTURES, digest, doc_coverage, grade, load_suite, oracle_ids, paired,
    require, sha_bytes, three_arm_order,
)

CONTEXT_DEFAULT = 4800
K_MAX = 4
PROTOCOL = 1
PUBLIC_REPORT = "synthetic_only_no_prompts_no_response_text"
SCOPE = "production standard RAG prompts, keyword fallback, source assembly and stream/done finalization; no web, account, reranking, embedding service, frontend/browser, real provider in replay"


def guarded_sandbox(sandbox: Path, allow_gateway: bool) -> None:
    """One CLI process, never touch original config, private records or active snapshot."""
    old_home = Path.home()
    denied = tuple((ROOT / prefix).resolve() for prefix in (
        ".env", "memory", "data/knowledge_runtime", "data/knowledge.db", "data/user_uploads", "data/workspace",
    )) + ((old_home / ".config/magpie").resolve(),)
    os.chdir(sandbox)
    for var in ("HOME", "USERPROFILE", "XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "TMPDIR"):
        os.environ[var] = str(sandbox)
    os.environ.update(KNOWLEDGE_SYNC_ENABLED="false", KNOWLEDGE_SYNC_RUNTIME_DIR=str(sandbox / "runtime"),
                      KNOWLEDGE_DB_PATH=str(sandbox / "absent-bundled.db"),
                      KNOWLEDGE_MANIFEST_PATH=str(sandbox / "absent-bundle.json"),
                      KNOWLEDGE_DIR=str(sandbox / "absent-sources"), RAG_ENABLED="false",
                      MAGPIE_WEB_SEARCH_ENABLED="false", CHAT_BACKGROUND_MAINTENANCE="false")
    for name in tuple(os.environ):
        if "API_KEY" in name or "TOKEN" in name or name.endswith("_PROXY"):
            os.environ.pop(name, None)
    def veto(event, args):
        if event in {"socket.connect", "socket.getaddrinfo"}:
            endpoint = args[-1] if event == "socket.connect" else args[:2]
            if not (allow_gateway and isinstance(endpoint, tuple) and endpoint[:2] == ("127.0.0.1", 3425)):
                raise PermissionError("RAG Eval network denied")
        elif event in {"open", "sqlite3.connect"}:
            if isinstance(args[0], (str, bytes, os.PathLike)):
                path = Path(os.fsdecode(args[0])).absolute()
                if any(path == item or item in path.parents for item in denied):
                    raise PermissionError("RAG Eval access to real data denied")
    sys.addaudithook(veto)


def make_snapshot(sandbox: Path, docs: list[dict], split: str, bank_digest: str):
    from app.knowledge.repository import KnowledgeRepository
    from app.knowledge.schema import InterviewQuestion
    from app.knowledge.snapshot import KnowledgeSnapshotManager

    snapshot = f"rag-eval-v1-{split}-{bank_digest[:12]}"
    manager = KnowledgeSnapshotManager(runtime_dir=sandbox / "runtime", bundled_db_path=sandbox / "absent.db",
                                       bundled_source_dir=sandbox / "absent", bundled_manifest_path=sandbox / "absent.json")
    release = manager.releases_dir / snapshot
    sources = release / "source" / "synthetic"
    sources.mkdir(parents=True)
    questions = []
    for doc in docs:
        file = f"synthetic/{doc['id']}.md"
        (release / "source" / file).write_text(f"## Q：{doc['title']}\n{doc['text']}\n", encoding="utf-8")
        questions.append(InterviewQuestion(id=doc["id"], question=doc["title"], expert_answer=doc["text"],
                                           dimension="synthetic", dimension_label="合成面试知识",
                                           source_file=file))
    db = release / "knowledge.db"
    (release / "manifest.json").write_text(json.dumps({"release_id": snapshot, "synthetic": True,
                                                      "question_count": len(questions), "bank_sha256": bank_digest}))
    repo = KnowledgeRepository(str(db), snapshot_id=snapshot)
    try:
        repo.replace_all(questions)
    finally:
        repo.close()
    return manager, snapshot, sha_bytes(db.read_bytes())


def limit_context(rows: list, assembly, budget: int) -> tuple[str, list, list[dict]]:
    """Whole already ranked sources, reusing production formatting; no ghost citations."""
    kept, drops = [], []
    for pos, row in enumerate(rows, 1):
        question, snapshot, _ = row
        assembled, _ = assembly([*kept, row])
        reason = ("top_k" if len(kept) >= K_MAX else "context_chars") if len(kept) >= K_MAX or len(assembled) > budget else None
        if reason:
            drops.append({"id": question.id, "snapshot": snapshot, "rank": pos, "reason": reason})
        else:
            kept.append(row)
    context, citations = assembly(kept)
    return context, citations, drops


async def run_arm(case: dict, arm: str, docs: dict, manager, snapshot: str, budget: int, timeout: float, backend) -> dict:
    from requests import ConnectionError as NoEmbedding
    from langchain_core.messages import HumanMessage, SystemMessage
    from app.interview import learn
    from app.knowledge import get_question, snapshot_manager
    from app.knowledge.schema import SearchResult
    from scripts.rag_eval_transport import observe_events

    assert arm in ARMS
    assembly, retrieve = learn._question_context, learn._retrieve_for_stream
    rank: list[str] = []
    offered: list[str] = []
    drops: list[dict] = []
    expected_path = "bypass_retriever" if arm == "none" else ("actual_keyword_fallback" if arm == "actual" else "injected_oracle_evidence")
    ctx_chars, generated_calls, retriever_calls = 0, 0, 0
    keyword_lane = None
    req_before = getattr(backend, "request_count", None)

    def pinned(requested=None):
        if requested != snapshot:
            raise FileNotFoundError("isolated evaluator rejects unfrozen snapshots")
        return manager.resolve(snapshot)

    def offline_embedding(*args, **kwargs):
        # Exercise real recoverable keyword fallback without dialing dummy ports.
        raise NoEmbedding("embedding intentionally offline in this evaluation")

    def filtered_retrieval(text, dimension, pinned_id, source):
        nonlocal retriever_calls, keyword_lane
        assert text == case["query"] and dimension == "synthetic" and source is None and pinned_id == snapshot
        if arm == "actual":
            retriever_calls += 1
            found, keyword_lane = retrieve(text, dimension, pinned_id, source)
        else:
            found = []
            for qid in oracle_ids(case):
                question = get_question(qid, snapshot_id=snapshot)
                if not question:
                    raise FileNotFoundError("oracle fixture lost exact source")
                found.append(SearchResult(question_id=qid, score=1.0, snapshot_id=snapshot,
                                          dimension=question.dimension, source_file=question.source_file))
            keyword_lane = False
        if any(x.snapshot_id != snapshot or x.question_id not in docs for x in found):
            raise ValueError("retrieval escaped the synthetic pinned bank")
        rank.extend(x.question_id for x in found)
        return found, bool(keyword_lane)

    def budgeted(rows):
        nonlocal ctx_chars
        context, citations, removed = limit_context(rows, assembly, budget)
        ctx_chars = len(context)
        offered[:] = [c["question_id"] for c in citations]
        drops[:] = removed
        return context, citations

    def factory(**kwargs):
        nonlocal generated_calls
        assert kwargs.get("temperature") == 0.3
        generated_calls += 1
        return backend

    async def no_evidence_baseline():
        # The product normally refuses before dispatch on empty evidence. To
        # compare the *same generator* with zero evidence, only this arm bypasses
        # that gate. It still uses the exact production prompts and text reader.
        model = factory(temperature=.3)
        prompt = [SystemMessage(content=learn.LEARN_SYSTEM_PROMPT.format(context="")),
                  HumanMessage(content=learn.LEARN_USER_PROMPT.format(question=case["query"]))]
        parts = []
        async for chunk in model.astream(prompt):
            if piece := learn.message_text(chunk):
                parts.append(piece)
                yield {"type": "token", "content": piece}
        yield {"type": "done", "answer": "".join(parts), "citations": [], "question_ids": []}

    reset = getattr(backend, "reset_observation", None)
    if reset:
        reset()
    failed_phase = None
    with patch.object(snapshot_manager, "resolve", pinned), patch.object(learn, "search", offline_embedding), \
         patch.object(learn, "_retrieve_for_stream", filtered_retrieval), patch.object(learn, "_question_context", budgeted), \
         patch.object(learn, "create_chat_model", factory):
        stream = no_evidence_baseline() if arm == "none" else learn.ask_stream(
            case["query"], dimension="synthetic", snapshot_id=snapshot, evidence_mode="standard")
        try:
            measured = await observe_events(stream, timeout_s=timeout, backend=backend)
        except sqlite3.DatabaseError:
            failed_phase = "index_error"
        except FileNotFoundError:
            failed_phase = "snapshot_or_source_error"
        except (ValueError, PermissionError, NoEmbedding):
            failed_phase = "isolation_or_retrieval_error" if not generated_calls else "generation_error"
    status = failed_phase or ("completed" if measured.status == "received" else measured.status)
    final = {} if failed_phase else measured.final or {}
    finish_reason = None if failed_phase else measured.finish_reason
    if status == "completed" and finish_reason in {"max_tokens", "length", "tool_use", "pause_turn"}:
        status = "output_truncated" if finish_reason in {"max_tokens", "length"} else "unexpected_nonfinal_stop"
    if status == "completed" and not final:
        status = "protocol_error"
    if status == "completed" and generated_calls and not str(final.get("answer") or "").strip():
        status = "empty_answer"
    # Normal model failure/dropped EOF/tool-only should not earn a refusal.
    if status == "completed" and not generated_calls:
        # An empty bank is not a clean no-match if lookup failed or the budget
        # discarded every result. Preserve these independently.
        if rank and not offered:
            status = "context_budget_exhausted" if drops else "source_resolution_error"
    if not isinstance(status, str) or not status.replace("_", "").isalnum() or len(status) > 64:
        status = "operational_error"
    row_grade = grade(case, docs, str(final.get("answer") or ""), final.get("citations") or [], offered, snapshot) if status == "completed" else None
    req_after = getattr(backend, "request_count", None)
    wire_calls = req_after - req_before if isinstance(req_after, int) and isinstance(req_before, int) else 0
    usage = measured.usage if generated_calls and not failed_phase else None
    return {"status": status, "lane": expected_path, "retrieval_calls": retriever_calls, "keyword_fallback": keyword_lane,
            "ranked": rank, "offered": offered, "dropped": drops, "context_chars": ctx_chars,
            "retrieved_facets": doc_coverage(case, rank) if arm == "actual" else None,
            "offered_facets": doc_coverage(case, offered), "grade": row_grade, "answer_dispatches": generated_calls,
            "actual_provider_model_requests": wire_calls, "first_visible_event_ms": None if failed_phase else measured.first_visible_ms,
            "total_event_ms": None if failed_phase else measured.total_ms,
            "partial_visible_output": False if failed_phase else bool(measured.visible_text) and status != "completed",
            "usage": usage, "finish_reason": finish_reason if generated_calls else None,
            "wire_first_visible_ms": getattr(backend, "last_first_visible_ms", None) if wire_calls else None,
            "wire_total_ms": getattr(backend, "last_total_ms", None) if wire_calls else None}


def stats(rows: list[dict], arm: str, label: str | None = None) -> dict:
    scoped = [r for r in rows if label is None or r["label"] == label]
    lane = [r["arms"][arm] for r in scoped]
    ok = [r for r in lane if r["status"] == "completed"]
    grades = [r["grade"] for r in ok]
    outcomes = sorted({r["status"] for r in lane})
    required = sum(r["required_facets"] for r in scoped)
    returned = [r["first_visible_event_ms"] for r in ok if r["first_visible_event_ms"] is not None]
    total = [r["total_event_ms"] for r in ok if r["total_event_ms"] is not None]
    dispatched = [r for r in lane if r["answer_dispatches"]]
    observed_usage = {}
    for field in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
        values = [r["usage"][field] for r in dispatched if r["usage"] and r["usage"].get(field) is not None]
        observed_usage[field] = {"calls_with_field": len(values), "dispatch_denominator": len(dispatched),
                                 "sum_reported_only": sum(values) if values else None}
    def timing(values):
        return {"reported_completed": len(values), "completion_denominator": len(ok),
                "median": round(statistics.median(values), 2) if values else None,
                "p95": round(sorted(values)[ceil(.95 * len(values)) - 1], 2) if len(values) >= 20 else None}
    return {"attempted": len(lane), "completed": len(ok),
            "strict_pass_all_attempts": sum(r["strict_pass"] for r in grades),
            "intentional_refusal_pass_all_unanswerable": (
                sum(r["strict_pass"] for r in grades) if label == "unanswerable" else None),
            "status_counts": {k: sum(r["status"] == k for r in lane) for k in outcomes},
            "required_facets_all_attempts": required,
            "retrieved_facets": sum(len(r["retrieved_facets"] or []) for r in lane) if arm == "actual" else None,
            "offered_facets": sum(len(r["offered_facets"]) for r in lane),
            "supported_final_facets": sum(len(r["supported_facets"]) for r in grades),
            "invalid_reference_cases": sum(bool(r["invalid_reference_numbers"]) for r in grades),
            "unbound_claim_cases": sum(r["unbound_gold_claims"] > 0 for r in grades),
            "contradicted_gold_cases": sum(bool(r["contradicted_gold_claim_numbers"]) for r in grades),
            "human_review_cases": sum(r["requires_human_review"] for r in grades),
            "answer_dispatches": sum(r["answer_dispatches"] for r in lane),
            "actual_provider_model_requests": sum(r["actual_provider_model_requests"] for r in lane),
            "first_visible_event_ms": timing(returned), "completed_total_event_ms": timing(total),
            "provider_first_visible_ms": timing([r["wire_first_visible_ms"] for r in ok if r["wire_first_visible_ms"] is not None]),
            "provider_usage": observed_usage}


def code_manifest() -> dict:
    files = ("scripts/eval_rag_three_arm.py", "scripts/rag_eval_contract.py", "scripts/rag_eval_transport.py",
             "app/interview/learn.py", "app/core/visible_reply.py", "app/core/reply_metrics.py",
             "app/core/llm_factory.py", "app/knowledge/service.py", "app/knowledge/snapshot.py",
             "app/knowledge/retriever.py", "app/knowledge/indexer.py", "app/knowledge/repository.py", "app/knowledge/search_index.py")
    version = {}
    for name in ("jieba", "numpy", "pydantic", "langchain-core", "httpx"):
        try:
            version[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            version[name] = None
    return {"code_sha256": {f: sha_bytes((ROOT / f).read_bytes()) for f in files}, "dependencies": version,
            "keyword_tokenizer": "jieba" if importlib.util.find_spec("jieba") else "project_built_in_fallback",
            "python": ".".join(map(str, sys.version_info[:3])), "sqlite": sqlite3.sqlite_version}


async def evaluate(args: argparse.Namespace, sandbox: Path, backend) -> dict[str, Any]:
    specs, bank, seal = load_suite(args.split)
    requested = getattr(args, "case", None)
    if requested:
        require(len(set(requested)) == len(requested) and set(requested) <= {c["id"] for c in specs},
                "unknown or duplicated case ID for this sealed split")
        specs = [s for s in specs if s["id"] in requested]
    else:
        specs = specs[:args.case_limit] if args.case_limit is not None else specs
    manager, sid, db_identity = make_snapshot(sandbox, bank, args.split, digest(bank))
    docs = {d["id"]: d for d in bank}
    manifest = {"dataset_id": seal["dataset_id"], "fixture_sha256": {
                    k: v for k, v in seal["sha256"].items() if k.startswith(args.split + "-")},
                "snapshot_id": sid, "bank_content_sha256": digest(bank), "initial_sqlite_sha256": db_identity,
                "candidate_protocol": PROTOCOL, "scope": SCOPE, "report_privacy": PUBLIC_REPORT, "split": args.split,
                "case_ids": [s["id"] for s in specs], "arm_schedule": "six stable permutations balanced in blocks of six",
                "routing": {"none": "same prompts, empty evidence, bypasses refusal gate",
                            "actual": "real retriever + keyword fallback + real production finalize",
                            "oracle": "only predestined allowed sources, same assembly/finalize, same no-match gate"},
                "context_chars": args.context_chars, "top_k": K_MAX, "timeout_s": args.timeout,
                "model": args.backend, "temperature": .3, "generation_output_token_cap": 512 if args.backend == "workbuddy" else None, "replay_makes_provider_calls": False, **code_manifest()}
    rows, stop = [], None
    stable_ids = [c["id"] for c in load_suite(args.split)[0]]
    for case in specs:
        order = three_arm_order(stable_ids.index(case["id"]))
        row = {"case": case["id"], "label": case["label"], "required_facets": len(case["facets"]), "order": order, "arms": {}}
        for arm in order:
            row["arms"][arm] = await run_arm(case, arm, docs, manager, sid, args.context_chars, args.timeout, backend)
            # Fail closed on wrong provider, invalid/timeout response or exhausted cap.
            if args.backend == "workbuddy" and row["arms"][arm]["status"] != "completed":
                stop = {"case": case["id"], "arm": arm, "status": row["arms"][arm]["status"]}
                break
        if set(row["arms"]) == set(ARMS):
            a, o = row["arms"]["actual"], row["arms"]["oracle"]
            row["diagnostics"] = None if a["status"] != "completed" or o["status"] != "completed" else {
                "required_not_retrieved": sorted({f["id"] for f in case["facets"]} - set(a["retrieved_facets"])),
                "retrieved_but_not_offered": sorted(set(a["retrieved_facets"]) - set(a["offered_facets"])),
                "offered_but_not_grounded": sorted(set(a["offered_facets"]) - set(a["grade"]["supported_facets"])),
                "oracle_still_fails_strict_quality": not o["grade"]["strict_pass"],
                "same_facet_coverage_actual_fails_oracle_passes": (
                    set(a["offered_facets"]) == set(o["offered_facets"]) and o["grade"]["strict_pass"] and not a["grade"]["strict_pass"])}
        rows.append(row)
        if stop:
            break
    complete_triplets = [r for r in rows if set(r["arms"]) == set(ARMS)]
    require(sha_bytes(manager.resolve(sid).db_path.read_bytes()) == db_identity, "synthetic pinned DB changed during eval")
    return {"manifest": manifest, "manifest_sha256": digest(manifest), "cases_planned": len(specs), "triplets_observed": len(complete_triplets),
            "stop_reason": stop, "scope_notes": [
                "Replay copies supplied text, not generative ability, no external tokens or provider latency.",
                "Manual semantic review necessary for unmatched paraphrases and unsupported assertions.",
                "Event first visible is client-observed at evaluator stream boundary, never browser paint time.",
                "Standard retrieval is real local keyword fallback; no full hybrid/semantic-lane performance claim.",
            ], "arms": {a: stats(complete_triplets, a) for a in ARMS},
            "strata": {label: {a: stats(complete_triplets, a, label) for a in ARMS} for label in sorted({s["label"] for s in specs})},
            "pairs": {f"{a}_to_{b}": paired(complete_triplets, a, b) for a, b in (
                ("none", "actual"), ("actual", "oracle"), ("none", "oracle"))}, "cases": rows}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--split", choices=("dev", "holdout"), default="dev")
    p.add_argument("--backend", choices=("replay", "workbuddy"), default="replay")
    p.add_argument("--allow-live", action="store_true", help="allow bounded real requests to local Magpie (may incur usage)")
    p.add_argument("--synthetic-only", action="store_true", help="affirm that only sealed synthetic inputs may be sent")
    subset = p.add_mutually_exclusive_group()
    subset.add_argument("--case-limit", type=int)
    subset.add_argument("--case", action="append", help="repeat exact built-in case IDs, never supply custom prompt text")
    p.add_argument("--context-chars", default=CONTEXT_DEFAULT, type=int)
    p.add_argument("--timeout", default=10.0, type=float)
    p.add_argument("--out", type=Path, help="JSON report output, or stdout")
    p.add_argument("--check", action="store_true", help="fail on operational errors, not predetermined quality")
    args = p.parse_args(argv)
    live = args.backend == "workbuddy"
    if not 1 <= args.context_chars <= 20000 or not .01 <= args.timeout <= 45 or args.case_limit is not None and args.case_limit < 1:
        p.error("invalid case, context or time budget")
    chosen = len(args.case) if args.case else args.case_limit
    if live and (not args.allow_live or not args.synthetic_only or chosen is None or chosen > 4):
        p.error("WorkBuddy requires --allow-live --synthetic-only and 1..4 explicit sealed cases (12 model-request hard cap)")
    if not live and (args.allow_live or args.synthetic_only):
        p.error("live-sensitive flags apply only to --backend workbuddy")
    out = args.out.resolve() if args.out else None
    if args.case:
        known = {c["id"] for c in load_suite(args.split)[0]}
        if len(set(args.case)) != len(args.case) or not set(args.case) <= known:
            p.error("unknown or duplicate ID for selected sealed split")
    if out:
        # Avoid accidentally overwriting fixture/seal/production files.
        if out.suffix != ".json" or out.exists() or ROOT / "data" in out.parents:
            p.error("--out must be a new .json report path outside repository data")
    logging.basicConfig(level=logging.ERROR)
    with tempfile.TemporaryDirectory(prefix="interviewtutor-rag-eval-") as tmp:
        sandbox = Path(tmp)
        guarded_sandbox(sandbox, live)
        from scripts.rag_eval_transport import ReplayBackend, WorkBuddyBackend
        backend = WorkBuddyBackend(allow_live=True, synthetic_only=True, max_requests=12, timeout_s=args.timeout) if live else ReplayBackend()
        response = asyncio.run(evaluate(args, sandbox, backend))
        raw = json.dumps(response, ensure_ascii=False, indent=2) + "\n"
        if out:
            with out.open("x", encoding="utf-8") as f:
                f.write(raw)
        else:
            sys.stdout.write(raw)
    errors = sum(cell["attempted"] - cell["completed"] for cell in response["arms"].values())
    return 2 if response["stop_reason"] or args.check and (errors or response["triplets_observed"] != response["cases_planned"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
