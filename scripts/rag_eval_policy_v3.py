"""Experimental, gold-blind retrieval policy; not imported by InterviewTutor."""
from __future__ import annotations
from dataclasses import dataclass
import re
from time import perf_counter

POLICY_VERSION="v3-bounded-evidence-and-exact-scope-1"
ASK_THRESHOLD=.10
ENTITY=re.compile(r"(?<![a-z0-9])[a-z]{1,8}[-_]\d{1,6}(?![a-z0-9])",re.I)
VERSION=re.compile(r"(?<![a-z0-9])v\d+(?:\.\d+){0,3}(?![a-z0-9])",re.I)
ENV=re.compile(r"正式(?:环境|服)?|线上(?:环境|服)?|预发(?:环境|服)?|沙箱(?:环境|服)?|测试(?:环境|服)")
NEGATION=re.compile(r"(?:不要(?:看|参考|回答)?|不(?:看|问|考虑|要)|不是|排除|而非)\s*(?:[：:]\s*)?$")
META=re.compile(r"^(?:只(?:要|看|问|比较)|请(?:回答|说明)|不要|不(?:看|问)|排除|而非)")
BREAK=re.compile(r"(?:(?:[；;]+)|(?:[，,。]?\s*(?:另外|另说|以及|同时也要)[，,：:\s]*)|(?:[，,]\s*(?=[^,，。；;]{2,20}(?:多久|多少|几|什么|哪些|谁|是否|能否))))")
NOISE=re.compile(r"(?:请问|你好|麻烦|帮我|一下|是什么|有哪些|有哪些|分别|具体|该如何|能不能|是多少|要不要|怎么样)")
CHINESE=re.compile(r"[\u4e00-\u9fff]+")


@dataclass(frozen=True)
class Scope:
    entities: frozenset
    denied_entities: frozenset
    versions: frozenset
    denied_versions: frozenset
    envs: frozenset
    denied_envs: frozenset


def split_markers(pattern,text,name=lambda x:x.casefold()):
    yes=set(); no=set()
    for item in pattern.finditer(text):
        value=name(item.group())
        postfix=re.match(r"\s*(?:的)?(?:不要|不看|不问|排除)",text[item.end():item.end()+9])
        (no if NEGATION.search(text[max(0,item.start()-14):item.start()]) or postfix else yes).add(value)
    return frozenset(yes-no),frozenset(no)


def env_name(x):
    return "prod" if x.startswith(("正式","线上")) else "staging" if x.startswith("预发") else "sandbox" if x.startswith("沙箱") else "test"


def scope(text):
    entity,not_entity=split_markers(ENTITY,text)
    version,not_version=split_markers(VERSION,text)
    env,not_env=split_markers(ENV,text,env_name)
    return Scope(entity,not_entity,version,not_version,env,not_env)


def title_scope(doc):
    return scope(doc["title"])


def terms(text):
    for expr in (ENTITY,VERSION,ENV,NOISE):
        text=expr.sub(" ",text)
    return set(g[i:i+2] for g in CHINESE.findall(text) for i in range(len(g)-1))


def asks(query):
    pieces=BREAK.split(query)
    # An appended constraint is not a separate unanswered content facet.
    picked=[q.strip() for q in pieces if len(terms(q))>=2 and (q==pieces[0] or not META.search(q.strip()))]
    return picked or [query]


def fit(asked,found):
    mismatch=[]; uncertain=[]
    for label,present,expected,denied in (
        ("entity",found.entities,asked.entities,asked.denied_entities),
        ("version",found.versions,asked.versions,asked.denied_versions),
        ("environment",found.envs,asked.envs,asked.denied_envs)):
        if present and present & denied and not present-denied:
            mismatch.append(label)
        elif present and expected and not present & expected:
            mismatch.append(label)
        elif expected and not present:
            uncertain.append(label)
    return mismatch,uncertain


def screen(candidates,docs,asked):
    good=[]; uncertain=[]; dropped=[]
    for hit in candidates:
        q=hit["id"]; doc=docs.get(q)
        if not doc:
            raise ValueError("candidate does not resolve to frozen bank")
        mismatch,unknown=fit(asked,title_scope(doc))
        if mismatch:
            dropped.append({"id":q,"because":mismatch})
        else:
            good.append(hit)
            if unknown:
                uncertain.append({"id":q,"unknown":unknown})
    return good,uncertain,dropped


def coverage(query,candidates,docs,signature,threshold=ASK_THRESHOLD):
    a=asks(query)
    covered=[]
    for ix,s in enumerate(a):
        focus=terms(s)
        peers=[docs[k["id"]] for k in candidates]
        ratios=[]
        for d in peers:
            # No family/label/gold or question when computing a search-result fingerprint.
            uncertainty=fit(signature,title_scope(d))[1]
            if not uncertainty:
                visible=terms(d["title"]+" "+d["text"])
                ratios.append(len(focus & visible)/len(focus) if focus else 1)
        if ratios and max(ratios)>=threshold:
            covered.append(ix)
    missing_scope=[]
    for name,expected in (("version",signature.versions),("environment",signature.envs),("entity",signature.entities)):
        if len(expected)<=1:
            continue
        seen=set().union(*(getattr(title_scope(docs[i["id"]]),{"version":"versions","environment":"envs","entity":"entities"}[name]) for i in candidates))
        if not expected<=seen:
            missing_scope.append(name)
    return {"requested_parts":len(a),"covered_parts":covered,"uncovered_parts":[i for i in range(len(a)) if i not in covered],
            "uncovered_scope_axes":missing_scope,"threshold":threshold}


def execute(query,docs,keyword,fetch_dense,threshold=ASK_THRESHOLD):
    """At most one dense lookup, then at most two eligible novel dense sources."""
    t0=perf_counter()
    asked=scope(query)
    out={"status":"completed","rank":[],"vector_fired":False,"observed_total_ms":None,"observed_embedding_ms":None,
         "operational":None,"source_policy_version":POLICY_VERSION,"dropped_wrong_scope":[],"unknown_scope":[],
         "gate":None,"fresh_dense_documents":0,"latency_measured":"contiguous keyword+policy+optional real dense in final run"}
    if keyword["status"]!="completed":
        out.update(status="error",route="keyword_error",operational=keyword["status"])
        return out
    safe,unsure,wrong=screen(keyword["rank"],docs,asked)
    pre=coverage(query,safe,docs,asked,threshold)
    out.update(rank=safe,dropped_wrong_scope=wrong,unknown_scope=unsure,gate=pre)
    if not pre["uncovered_parts"] and not pre["uncovered_scope_axes"]:
        out.update(route="scope_and_keyword_sufficient")
    else:
        out.update(vector_fired=True,route="missing_keyword_evidence")
        vec=fetch_dense()
        out["observed_embedding_ms"]=vec["observed_embedding_ms"]
        if vec["status"]!="completed":
            # Preserve known keyword evidence without awarding an OK abstention.
            out.update(status="degraded" if safe else "error",operational=vec["status"],route="dense_unavailable")
        else:
            safe_vec,u,w=screen(vec["rank"],docs,asked)
            present={x["id"] for x in safe}
            eligible=[x for x in safe_vec if x["id"] not in present]
            # Screen the Top-4 first, then take up to two eligible additions.
            # Reserve at most four final sources and avoid evicting scope-fit keyword hits.
            fresh=eligible[:min(2,max(0,4-len(safe)))]
            kept=safe
            if len(safe)==4 and eligible:
                for proposal in eligible:
                    candidate=[*safe[:-1],proposal]
                    newer=coverage(query,candidate,docs,asked,threshold)
                    old_parts=set(pre["uncovered_parts"]); new_parts=set(newer["uncovered_parts"])
                    old_scope=set(pre["uncovered_scope_axes"]); new_scope=set(newer["uncovered_scope_axes"])
                    if new_parts<=old_parts and new_scope<=old_scope and (new_parts!=old_parts or new_scope!=old_scope):
                        kept=safe[:-1]
                        fresh=[proposal]
                        out["replaced_tail_source"]=safe[-1]["id"]
                        break
            # Distinguish candidates rejected in two lanes from two different wrong papers.
            merged_wrong={d["id"]:d for d in [*wrong,*w]}
            out.update(rank=[*kept,*fresh],fresh_dense_documents=len(fresh),
                       dropped_wrong_scope=list(merged_wrong.values()),unknown_scope=list({x["id"]:x for x in [*unsure,*u]}.values()))
    out["policy_branch_ms"]=round(1000*(perf_counter()-t0),3)
    out["remaining_gate"]=coverage(query,out["rank"],docs,asked,threshold)
    return out


def sensitivity(query,docs,keyword,dense):
    """Read-only replay from identical actual retrieval. No time entered as measured."""
    return {str(t):execute(query,docs,keyword,lambda:dense,threshold=t) for t in (.10,.20,.30)}
