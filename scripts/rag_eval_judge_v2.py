"""Conservative preregistered-claim RAG judge v2; no model, no semantic inference."""
from __future__ import annotations

from collections import Counter
import re
import unicodedata

from scripts.rag_eval_contract import REF

CATEGORIES = ("exact", "registered_paraphrase", "registered_table", "abstention",
              "disclosure", "contradicted", "wrong_binding", "invalid_reference", "needs_review")
HEADINGS = {"结论", "说明", "答案", "回答", "已知", "未知", "依据", "参考", "引用", "小结", "无法确认",
            "可以确认的内容", "不能确认的内容", "资料未覆盖", "版本对比", "工程说明", "材料局限"}
COLS = {"对象", "范围", "主题", "问题", "指标", "版本", "结论", "说明", "时间", "策略", "值", "来源",
        "引用", "依据", "证据", "编号", "角色", "行为", "规则", "操作", "能力"}
PLAIN_ABSTAIN = {"题库证据不足", "材料不足以回答", "无法根据已有材料回答", "没有足够题库证据",
                 "没有找到足够的题库证据", "没有足够相关材料回答"}
ABSTAIN = re.compile(r"未(?:提及|找到|覆盖|记录|给出|公布|记载|提供)|无法(?:确认|回答|判断|给出)|"
                     r"没有(?:足够|给出|找到|任何|提及|覆盖|相关)|资料不足|材料不足|证据不足|尚不明确")
CLAUSE_END = re.compile(r"[。！？；;]+(?:(?:[ \t]*)(?:\[\d+\]|【\d+】))*")
GFM_SEP = re.compile(r"^:?-{3,}:?$")


def norm(text):
    text = unicodedata.normalize("NFKC", text)
    # Strip markup and terminal mechanics only. Keep meaningful signs,
    # internal punctuation, units, explicit entity/scope, and qualifiers.
    return re.sub(r"[\s*]", "", text).lower().strip("。；;.！!？?")


def split_table(line):
    parts = re.split(r"(?<!\\)\|", line.strip())
    if len(parts) < 3 or parts[0] or parts[-1]:
        return None
    return [x.strip().replace(r"\|","|") for x in parts[1:-1]]


def clauses(line):
    start=0
    for end in CLAUSE_END.finditer(line):
        yield line[start:end.end()]
        start=end.end()
    if start<len(line):
        yield line[start:]


def refs(line):
    return [int(x or y) for x,y in REF.findall(line)]


def units(text):
    """One semantic sentence or one whole explicitly registered table row."""
    lines=text.splitlines()
    i=0
    while i<len(lines):
        line=lines[i].strip()
        header=split_table(line)
        delimiter=split_table(lines[i+1]) if i+1<len(lines) else None
        if header and delimiter and len(header)==len(delimiter) and all(GFM_SEP.fullmatch(x) for x in delimiter):
            if not set(map(norm,header)) <= COLS:
                yield line, None, refs(line)
            i+=2
            while i<len(lines):
                cells=split_table(lines[i])
                if not cells or len(cells)!=len(header):
                    break
                source=refs(lines[i])
                cleaned=[norm(REF.sub("",cell)) for cell in cells]
                yield "",tuple(x for x in cleaned if x),source
                i+=1
            continue
        i+=1
        if not line or re.fullmatch(r"[-*_]{3,}",line):
            continue
        title=re.sub(r"^#{1,6}\s+","",line)
        if title!=line and norm(title) in HEADINGS:
            continue
        line=re.sub(r"^(?:[-*+]|\d+[.)、])\s+","", title)
        for part in clauses(line):
            found=refs(part)
            value=norm(REF.sub("",part))
            if value or found:
                yield value,None,found


def admissible_refs(numbers,citations,offered,bank,snapshot):
    valid=set(); invalid=[]
    for ref in set(numbers):
        candidate=citations[ref-1] if 1<=ref<=len(citations) else {}
        qid=candidate.get("question_id")
        if (qid in bank and qid in offered and candidate.get("snapshot_id")==snapshot
                and candidate.get("source_file")==f"synthetic/{qid}.md"):
            valid.add(qid)
        else:
            invalid.append(ref)
    return valid,sorted(invalid)


def judge(case, bank, answer, citations, offered, snapshot):
    """Quality and actionability are separate; unknown assertions are not accusations."""
    offered=set(offered)
    supported={}; disposition=Counter(); evidence=[]
    unknown_count=wrong_count=0
    disclosed=set(); abstention=False; conflict=False
    wrong_forms={norm(s) for s in case.get("deny_claims",[])}
    for unit,table,numbers in units(answer):
        valid,invalid=admissible_refs(numbers,citations,offered,bank,snapshot)
        if invalid:
            disposition["invalid_reference"]+=1
            evidence.append({"reason":"invalid_reference","numbers":invalid})
        if table is None and unit in wrong_forms:
            disposition["contradicted"]+=1
            wrong_count+=1
            continue
        found=[]
        for facet in case["facets"]:
            if table is not None and table in {tuple(norm(x) for x in xs) for xs in facet.get("table_aliases",[])}:
                found.append((facet,"registered_table"))
            elif table is None:
                if unit in {norm(e["quote"]) for e in facet["allowed"]}:
                    found.append((facet,"exact"))
                elif unit in {norm(x) for x in facet.get("aliases",[])}:
                    found.append((facet,"registered_paraphrase"))
        if found:
            # One clause cannot silently bind ambiguous competing facts.
            if len(found)!=1:
                disposition["needs_review"]+=1
                unknown_count+=1
                continue
            f,kind=found[0]
            allowed={e["doc"] for e in f["allowed"] if e["doc"] in bank and e["quote"] in bank[e["doc"]]["text"]}
            if not valid or not valid<=allowed or invalid:
                disposition["wrong_binding"]+=1
                wrong_count+=1
                evidence.append({"reason":"wrong_binding","facet":f["id"],"cited":sorted(valid)})
            else:
                if f["id"] not in supported or kind=="exact":
                    supported[f["id"]]=kind
                disposition[kind]+=1
                evidence.append({"reason":kind,"facet":f["id"],"sources":sorted(valid)})
            continue
        if not numbers and table is None and norm(unit) in {norm(v) for v in case.get("disclosures",[])}:
            disposition["disclosure"]+=1
            conflict=True
            continue
        # The structured abstention path is narrow: scope must be preregistered
        # or wording explicitly on the safe list. Unknown free text needs review.
        if not numbers and table is None and ABSTAIN.search(unit):
            ruled={m for m in case.get("missing",[]) if norm(m) in unit}
            blocked=re.search(r"(?:但|不过|然而|实际上)|\d",unit)
            if not blocked and (ruled or unit in PLAIN_ABSTAIN or unit in {norm(x) for x in case.get("abstention_aliases",[])}):
                abstention=True
                disclosed.update(ruled)
                disposition["abstention"]+=1
                continue
        if table is not None or unit:
            disposition["needs_review"]+=1
            unknown_count+=1
    needed=len(case["facets"])
    scope_ok=(case["label"]!="partial" or set(case["missing"])<=disclosed) and (
           case["label"]!="conflict" or conflict) and (case["label"]!="unanswerable" or abstention) and (
           case["label"]!="answerable" or not abstention)
    if wrong_count or disposition["invalid_reference"]:
        state="invalid_evidence"
    elif unknown_count:
        state="manual_review_needed"
    elif len(supported)!=needed or not scope_ok:
        state="insufficient_or_undisclosed"
    else:
        state="pass"
    return {"state":state,"strict_pass":state=="pass","supported_facets":supported,
            "required_facets":needed,"disposition":{k:disposition[k] for k in CATEGORIES},
            "explicit_abstention":abstention,"missing_disclosed":sorted(disclosed),
            "conflict_disclosed":conflict,"links":evidence}
