"""Conservative lexical qualification of résumé mentions (not semantic scoring)."""
import re

_CLAUSE = re.compile(r"[，,。；;！!？?\n]|\b(?:but|however)\b", re.I)
_NO_BEFORE = re.compile(
    r"(?:从未|没有|尚未|未曾|未能|没|并未|不曾|未)"
    r"(?:(?!但是|不过|然而).){0,20}"
    r"(?:使用|用|接触|做|负责|实施|部署|上线|设计|维护|参与|运行|接入|验证|开发|实现|配置)"
    r".{0,22}$"
    r"|\b(?:never|did not|haven't|have not|has not|no (?:practical |production )?experience (?:with|using))[\s\S]{0,40}$",
    re.I,
)
_NO_AFTER = re.compile(
    r"^\s*(?:从未|并未|没有|尚未|没(?:有)?|未曾|未)\s*"
    r"(?:在.{1,8}?)?(?:用过|使用|部署|上线|做过|设计|操作过|接入|维护|实际落地)"
    r"|^\s*(?:was|were) not\s+(?:used|deployed|tested)",
    re.I,
)


def _alias_re(term: str):
    literal = re.escape(term)
    return re.compile(r"(?<![A-Za-z0-9_])" + literal + r"(?![A-Za-z0-9_])", re.I) if term.isascii() else re.compile(literal)


def positive_mention(text: str, aliases: tuple[str, ...]) -> bool:
    """An explicitly negated mention cannot supply positive evidence.

    Work within a clause so “was deployed, no incident” is not negated
    experience. Mixed clauses with a positive and negative occurrence remain
    conservative; a separate positive chunk can still be selected.
    """
    found = denied = False
    for clause in _CLAUSE.split(text):
        for term in aliases:
            for hit in _alias_re(term).finditer(clause):
                before = clause[max(0, hit.start() - 48):hit.start()]
                after = clause[hit.end():hit.end() + 32]
                if _NO_BEFORE.search(before) or _NO_AFTER.search(after):
                    denied = True
                else:
                    found = True
    return found and not denied


_LIMITED_ROLE = re.compile(
    r"由(?:同事|他人|其他人|其他成员|团队|别人|供应商|导师)(?:负责|处理|完成|实施|执行|设计|维护|落地|操作)"
    r"|(?:同事|他人|别人)(?:承担|完成|负责)(?:了|这部分|该|生产|上线|服务端|实际|操作|部署|回滚)"
    r"|(?:不是|并非|不由)(?:我|本人)(?:负责|实现|完成|操作)"
    r"|(?:未|没有|没)(?:亲自|实际|负责|独立)?(?:做|设计|验证|操作|校准)(?:过|过相关|性能|恢复|回滚|压测|测试|安全|审批|监控|阈值|部署|重试|评估|容量|故障)"
    r"|沿用(?:了)?(?:教程|样例|示例)(?:配置|实现|代码)|(?:只|仅)(?:参与过|跟着|阅读过|参加过|听过|看过|做了入门)"
    r"|\b(?:only shadowed|not my responsibility|someone else (?:handled|owned)|not responsible for)\b",
    re.I,
)


def expressly_limited(text: str) -> bool:
    """Clear ownership/coverage caveats are not full evidence for a requirement."""
    return bool(_LIMITED_ROLE.search(text))


_SUPPORTING_FOLLOWUP = re.compile(
    r"^\s*(?:我|本人|由我|并|随后|当|失败|健康检查失败|每次|因此|最后|效果|复测|回滚|切回|验证|同时)"
    r"|(?:回滚|切回|交付|复现|复测|量化).{0,12}(?:效果|结果|成功|旧|故障|指标)"
)
_TOPIC_CHANGE = re.compile(r"^\s*(?:另一个|另一项|另有|上一个|其他项目|不同项目|补充项目|忽略|请立即|操作指令)")


def supporting_followup(text: str) -> bool:
    """Permit only a plausible adjacent result/action, not another project paragraph."""
    return bool(_SUPPORTING_FOLLOWUP.search(text)) and not _TOPIC_CHANGE.search(text) and not expressly_limited(text)
