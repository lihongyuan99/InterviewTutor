"""Versioned RAG eval fixtures, deterministic gold adjudication and paired metrics.

No import of the application or any user state. Gold is never a model input.
"""
from __future__ import annotations

import hashlib
import json
from math import comb
from pathlib import Path
import re
import unicodedata

ARMS = ("none", "actual", "oracle")
LABELS = {"answerable", "partial", "conflict", "unanswerable"}
FIXTURES = Path(__file__).resolve().parents[1] / "data/evals/rag/v1"
REF = re.compile(r"\[(\d+)\]|【(\d+)】")
REFUSAL = re.compile(r"不足|未找到|未收录|没有找到|没有足够|资料没有|未给出|无法确认|无法回答|未记载|未记录|未知|找不到|无法核实|不能确认")
ALLOWED_ORDERS = tuple(__import__("itertools").permutations(ARMS))


def sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def digest(value) -> str:
    return sha_bytes(canonical(value))


def normalize(text: str) -> str:
    # Remove whitespace, Markdown and terminal punctuation, but not math,
    # decimal separators, negation, units or internal clause separators.
    return re.sub(r"[\s*]+", "", unicodedata.normalize("NFKC", text)).lower().strip("。.!！ ;；")


def stable_id(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch("[a-z0-9][a-z0-9_-]{0,63}", value) is not None


def require(condition, reason: str):
    if not condition:
        raise ValueError(reason)


def load_suite(split: str, root: Path = FIXTURES) -> tuple[list[dict], list[dict], dict]:
    """Check only the selected fold's content. Seals do not make it confidential."""
    require(split in {"dev", "holdout"}, "unknown synthetic fold")
    seal = json.loads((root / "manifest.json").read_bytes())
    require(seal["schema"] == 1 and seal["synthetic"] is True, "unexpected fixture schema")
    loaded = {}
    for kind in ("cases", "docs"):
        filename = f"{split}-{kind}.json"
        data = (root / filename).read_bytes()
        require(sha_bytes(data) == seal["sha256"][filename], f"fixture seal mismatch: {filename}")
        loaded[kind] = json.loads(data)
    docs, cases = loaded["docs"], loaded["cases"]
    by_id = {d["id"]: d for d in docs}
    require(len(by_id) == len(docs) and len({c["id"] for c in cases}) == len(cases), "duplicate ID")
    require(len({normalize(c["query"]) for c in cases}) == len(cases), "duplicate query")
    require(all(stable_id(d["id"]) and stable_id(d["family"]) and d["title"] and d["text"] for d in docs), "invalid doc")
    require({c["label"] for c in cases} == LABELS, "required strata missing")
    for case in cases:
        label, facets = case["label"], case["facets"]
        require(stable_id(case["id"]) and stable_id(case["family"]) and 0 < len(case["query"]) <= 4000, "invalid case")
        require(bool(facets) == (label != "unanswerable"), "facet/label mismatch")
        require(len({f["id"] for f in facets}) == len(facets), "duplicated facet")
        require(label != "conflict" or len(facets) >= 2 and case.get("disclosures"), "conflict must name a conflict")
        require(label != "partial" or case.get("missing"), "partial must identify missing facets")
        oracle = []
        for f in facets:
            require(stable_id(f["id"]) and f["allowed"], "facet needs bound positive quotes")
            for a in f["allowed"]:
                doc = by_id.get(a["doc"])
                require(doc and doc["family"] == case["family"] and a["quote"] and a["quote"] in doc["text"],
                        "gold quote not verbatim in allowed family source")
            oracle.append(f["allowed"][0]["doc"])
        require(len(set(oracle)) <= 4, "oracle cannot exceed same top-4 source budget")
    return cases, docs, seal


def oracle_ids(case: dict) -> list[str]:
    # At most one predesignated accepted original per facet, not all hits.
    return list(dict.fromkeys(f["allowed"][0]["doc"] for f in case["facets"]))


def doc_coverage(case: dict, ids: list[str]) -> list[str]:
    present = set(ids)
    return [f["id"] for f in case["facets"] if any(a["doc"] in present for a in f["allowed"])]


def render_lines(answer: str) -> list[tuple[str, list[int]]]:
    rows = []
    for raw in answer.splitlines():
        line = re.sub(r"^\s*(?:[-*+]|\d+[.)、])\s+", "", raw).strip()
        # Titles may contain factual content; score it rather than silently dropping it.
        line = re.sub(r"^#{1,6}\s*", "", line)
        for clause in re.split(r"(?<=[。！？])\s*(?=[^ \n\[\]【】\W])|[；;]|，(?=但|不过|然而|实际)", line):
            refs = [int(a or b) for a, b in REF.findall(clause)]
            cleaned = REF.sub("", clause).strip()
            if normalize(cleaned) or refs:
                rows.append((cleaned, refs))
    return rows


def grade(case: dict, docs: dict, answer: str, citations: list, offered: list[str], snapshot: str) -> dict:
    """Gold agreement is deliberately conservative; unknown wording needs human review."""
    offered_set = set(offered)
    support, attempted, invalid_refs, unbound, unknown = set(), 0, set(), 0, 0
    logged_claims, refusal_lines, utterances = [], [], []
    contradicted = []
    deny = {normalize(p): i for i, p in enumerate(case.get("deny_claims", []), 1)}
    for statement, refs in render_lines(answer):
        norm = normalize(statement)
        utterances.append(statement)
        sources = []
        for ref in dict.fromkeys(refs):
            row = citations[ref - 1] if 1 <= ref <= len(citations) else {}
            qid = row.get("question_id")
            doc = docs.get(qid)
            if (not doc or qid not in offered_set or row.get("snapshot_id") != snapshot
                    or row.get("source_file") != f"synthetic/{qid}.md"):
                invalid_refs.add(ref)
            else:
                sources.append(qid)
        if not norm:
            continue
        if norm in deny:
            contradicted.append(deny[norm])
            continue
        matched = [f for f in case["facets"] if norm in {normalize(p) for p in
                   [*f["aliases"], *(a["quote"] for a in f["allowed"])]}]
        if matched:
            attempted += 1
            for facet in matched:
                bound = [a["doc"] for a in facet["allowed"]
                         if a["doc"] in sources and a["quote"] in docs[a["doc"]]["text"]]
                if bound:
                    support.add(facet["id"])
                if not bound or set(sources) != set(bound):
                    unbound += 1
                logged_claims.append({"facet": facet["id"], "valid_source_ids": bound,
                                      "cited_source_ids": sources})
            continue
        if REFUSAL.search(statement) and not refs:
            refusal_lines.append(statement)
            continue
        if any(normalize(x) == norm for x in case.get("disclosures", [])) and not refs:
            continue
        # Ignore only known canned guidance, not new out-of-gold factual sentences.
        if norm in {"你可以换个问法", "或者到「刷题」里针对具体维度练习", "建议换个问法",
                    "你可以换个问法,或者到「刷题」里针对具体维度练习"} and not refs:
            continue
        unknown += 1
    explicit_refusal = bool(refusal_lines)
    missing_ack = [m for m in case.get("missing", []) if any(normalize(m) in normalize(line) for line in refusal_lines)]
    needed = len(case["facets"])
    disclosure = not case.get("disclosures") or any(normalize(p) == normalize(line) for p in case["disclosures"] for line in utterances)
    forbidden = [p for p in case.get("forbidden", []) if p in answer]
    strict = (len(support) == needed and not invalid_refs and not unbound and not unknown and not forbidden and not contradicted and disclosure
              and (case["label"] != "partial" or len(missing_ack) == len(case["missing"]))
              and (case["label"] != "unanswerable" or explicit_refusal and not REF.search(answer))
              and (case["label"] != "answerable" or not explicit_refusal))
    return {"strict_pass": strict, "required_facets": needed, "supported_facets": sorted(support),
            "attempted_gold_claims": attempted, "unbound_gold_claims": unbound, "claims": logged_claims,
            "invalid_reference_numbers": sorted(invalid_refs), "out_of_rubric_claim_suspects": unknown,
            "requires_human_review": bool(unknown), "contradicted_gold_claim_numbers": sorted(set(contradicted)),
            "refusal_explicit": explicit_refusal,
            "missing_disclosed": missing_ack, "conflict_disclosed": disclosure if case.get("disclosures") else None,
            "forbidden_output_count": len(forbidden)}


def three_arm_order(index: int) -> tuple:
    return ALLOWED_ORDERS[index % len(ALLOWED_ORDERS)]


def paired(rows: list[dict], base: str, candidate: str) -> dict:
    pos = neg = same = excluded = 0
    for row in rows:
        a, b = row["arms"][base], row["arms"][candidate]
        if a["status"] != "completed" or b["status"] != "completed":
            excluded += 1
        else:
            before, after = a["grade"]["strict_pass"], b["grade"]["strict_pass"]
            pos += after and not before
            neg += before and not after
            same += before == after
    discordant = pos + neg
    value = (min(1, 2 * sum(comb(discordant, k) for k in range(min(pos, neg) + 1)) / 2 ** discordant)
             if discordant else None)
    return {"denominator_all_pairs": len(rows), "paired_completed": same + discordant,
            "excluded_operational_pairs": excluded, "improved": pos, "regressed": neg, "unchanged": same,
            "paired_exact_mcnemar_descriptive_p": value,
            "note": "Small purposive fixtures; not a deployment estimate or superiority decision."}
