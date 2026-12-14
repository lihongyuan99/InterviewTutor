#!/usr/bin/env python3
"""Opt-in local workspace showcase. Never calls a provider or edits a real goal.

Preview proposal: ./tutor/bin/python scripts/seed_local_showcase.py
Install once:     ./tutor/bin/python scripts/seed_local_showcase.py --apply
Run during a quiet moment. No server restart is required. This is not a reset tool.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import sqlite3
import stat
import sys
import tempfile
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[1]
SPEC = Path("web/src/lib/local-demo-goal.json")
INDEX = Path("task_index/tasks.json")
SCORE_KEYS = ("correctness", "depth", "tradeoff_reasoning", "engineering_evidence", "clarity")


class SeedError(RuntimeError):
    pass


class Topic(NamedTuple):
    suffix: str
    early: str
    later: str
    strength: str
    gap: str


TOPICS = {
    "retrieval": Topic("bd026eb2", "先将文档切块并向量化，按与用户问题的相似度召回，再交给模型回答。", "将手册按章节切块并保留出处。关键词查工单编号，向量查同义问法，融合后重排。只用可引用原文生成；新旧索引并行抽样对比 Recall@K，索引坏了时回到可用的旧版本。", "能串起索引、召回、重排与引用。", "未比较不同索引和重排对召回的影响。"),
    "ranking": Topic("92dcff3d", "我会提高召回数量，再在低质量回答里抽查是否有相关文档。", "先拆 Gold 证据召回、重排顺序、上下文截断和生成引用；固定同题做无检索、实际检索、人工证据对照，记录分阶段 Recall@K、证据支持率与首字耗时。", "能按召回、重排、上下文、生成四段归因。", "缺少固定样本和分阶段失败归因。"),
    "facts": Topic("8af274bc", "查询产品手册后给模型一段出处，提示模型不要编造。", "只准使用对应版本的原文，逐条保留段落 ID；证据不足时明确说缺什么，不根据旧版本猜测；抽检高风险回答并根据错误类型转人工。", "能把拒答与引用落实到业务风险。", "没有验证引用是否支持结论，也没说明何时拒答。"),
    "architecture": Topic("d077c252", "客服咨询不确定，我会用 ReAct 根据工具反馈不断调整。", "开放客服用受限 ReAct；固定日报用先规划后执行。把权限判断留在确定性步骤，让查询失败从检查点重试，并用重复调用率和成功耗时对比两条路径。", "用任务不确定性与恢复边界解释架构取舍。", "没有交代固定流程、步数预算或失败恢复。"),
    "schema": Topic("84633765", "我会在 Schema 写明字段类型，服务端用 Pydantic 再校验一次。", "用 Schema 限制类型和枚举，Pydantic 校验失败最多给两次修正机会；订单归属和操作者权限由业务层二次确认，同一个写操作使用幂等键。", "明确区分语法校验、权限和执行幂等。", "漏掉了订单归属与用户权限的业务校验。"),
    "metrics": Topic("247f50b8", "上线后统计问题解决率、平均耗时和模型调用费用。", "按意图分桶，记录任务完成率和转人工率；同时看 P95 端到端时延以及每个成功任务的实际费用，对失败回放按检索、参数、执行或生成归因。", "用成功任务成本和失败归因而非单看准确率。", "缺端到端分位耗时、失败归因和成功口径。"),
    "memory": Topic("7b6bd3a9", "把早期对话变成滚动摘要，保留最近几轮原文。", "保留用户的硬约束和近期关键证据为带来源的结构字段；摘要存独立版本和原文游标、可重建；按预算压缩工具长输出，摘要失败回退最后成功检查点。", "区分原文、可重建摘要与不可丢的约束。", "没有说明如何保护硬约束与验证压缩后事实。"),
    "framework": Topic("5feb6004", "用了 LangGraph，因为工作流用节点和边表达，后续方便加功能。", "售后工单涉及人工审批，用 LangGraph 的状态图、可恢复检查点和分支；只读 FAQ 用更简单的线性流程。代价是状态 schema 要版本化，单测覆盖节点恢复。", "能说清具体场景与框架的额外成本。", "没有举出真实流程约束或说明替代方案。"),
    "cost": Topic("914ed6a4", "用便宜模型和缓存，限制每次调用的输出长度。", "先按任务复杂度分流，稳定输入前缀复用缓存；记录实际非缓存输入而非只看命中率。按成功任务成本、P95 和质量门槛做三者对照，异常时只停高成本分支。", "能衡量命中、实际成本和质量的取舍。", "没定义成功任务成本和质量降级的边界。"),
    "bm25": Topic("c89e44d2", "BM25 查关键词，向量查语义，我会把两组结果放一起做重排。", "关键词查型号和错误码，向量找改写的问法。先按各自排序做 RRF，再按查询一致性核对证据。线上监控两个通道在不同查询桶的命中和重复候选。", "能用错误码和口语化问法解释双通道。", "没说明分数尺度不同如何融合，也没验证不同问法表现。"),
    "multi": Topic("1ece87d9", "作者实现功能，审查者按结构化 JSON 给出修改意见。", "作者与审查者独立，手递交变更范围、证据、审查状态和剩余预算。审查无法通过则阻止合并，限定重试并转人工；写操作只允许一个主体。", "区分作者、审查与副作用权限。", "未限制失败循环，缺少批准和退出条件。"),
}

# 4 reports (3 + 3 + 3 + 5) and 6 individual practices; never count the reports
# again. A report's results and the progress entries share these attempts.
ACTIVITY = (
    (12, "diagnostic", (("retrieval", 2), ("schema", 2), ("architecture", 3))),
    (10, "", (("framework", 3),)),
    (8, "mock", (("metrics", 2), ("memory", 3), ("framework", 3))),
    (6, "", (("facts", 2), ("ranking", 3))),
    (4, "diagnostic", (("retrieval", 4), ("schema", 4), ("architecture", 4))),
    (3, "", (("bm25", 3), ("cost", 4))),
    (2, "mock", (("architecture", 5), ("schema", 4), ("metrics", 3), ("memory", 3), ("ranking", 4))),
    (1, "", (("multi", 2),)),
)


def _json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _text(data) -> bytes:
    return json.dumps(data, ensure_ascii=False, indent=2).encode()


def _catalog(db: Path) -> dict[str, tuple[str, str]]:
    if not db.is_file():
        raise SeedError("找不到所选题库快照。")
    suffixes = [topic.suffix for topic in TOPICS.values()]
    connection = sqlite3.connect(db.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    try:
        rows = connection.execute(
            "SELECT id, question FROM knowledge WHERE substr(id, -8) IN (" +
            ",".join("?" for _ in suffixes) + ")", suffixes,
        ).fetchall()
    finally:
        connection.close()
    by_suffix = {qid[-8:]: (qid, title) for qid, title in rows}
    if len(rows) != len(suffixes) or len(by_suffix) != len(suffixes):
        raise SeedError("当前快照缺少原题或题 ID 冲突；不会替换或写入。")
    return by_suffix


def _db_path(repo: Path) -> Path:
    runtime = repo / "data/knowledge_runtime"
    pointer = runtime / "current.json"
    release = _json(pointer).get("current_release_id", "bundled") if pointer.is_file() else "bundled"
    if release in ("bundled", "legacy"):
        return repo / "data/knowledge.db"
    if not isinstance(release, str) or not re.fullmatch(r"[A-Za-z0-9._-]+", release) or release in (".", ".."):
        raise SeedError("当前题库快照 ID 无效。")
    return runtime / "releases" / release / "knowledge.db"


def build_fixture(spec: dict, catalog: dict[str, tuple[str, str]], now: datetime):
    # Import the same application models used by HTTP; no model or application startup.
    from app.interview.models import InterviewQuestionResult, InterviewReport, InterviewSession, QuestionProgress

    goal_id, user_id = spec["goalId"], spec["userId"]
    if (goal_id, user_id) != ("task_demo_showcase_local_v1", "local_showcase_fixture_v1"):
        raise SeedError("拒绝写入未保留的演示命名空间。")
    if not set(spec["favorites"]) <= {qid for qid, _ in catalog.values()}:
        raise SeedError("演示收藏无法定位原题。")

    files: dict[Path, bytes] = {}
    progress: dict[str, dict] = {}
    report_ids = []
    for event, (days, mode, records) in enumerate(ACTIVITY, 1):
        occurred = (now - timedelta(days=days)).replace(hour=19, minute=10 + event, second=0, microsecond=0)
        report_questions = []
        for i, (key, level) in enumerate(records, 1):
            topic = TOPICS[key]
            qid, question = catalog[topic.suffix]
            answer = topic.later if level >= 4 else topic.early
            gap = [topic.gap] if level <= 3 else []
            scores = dict(zip(SCORE_KEYS, (min(5, level + 1), level, level, level if level >= 4 else level - 1, min(5, level + 1))))
            result = InterviewQuestionResult(question_id=qid, question=question, answer=answer, overall_level=level,
                                             scores=scores, strengths=[topic.strength] if not gap else [], missing_points=gap)
            report_questions.append(result)
            old = progress.get(qid, {})
            attempt_id = uuid.uuid5(uuid.NAMESPACE_URL, f"{goal_id}/{event}/{i}").hex
            row = QuestionProgress(
                user_id=user_id, goal_id=goal_id, question_id=qid, attempts=old.get("attempts", 0) + 1,
                best_level=max(level, old.get("best_level", 0)), last_level=level, last_scores=scores,
                missing_points=gap, last_reviewed_at=occurred.strftime("%Y-%m-%d %H:%M:%S"),
                study_days=sorted(set([*old.get("study_days", []), occurred.date().isoformat()])),
                next_review_at=(occurred + timedelta(days={1: 1, 2: 1, 3: 3, 4: 7, 5: 14}[level])).strftime("%Y-%m-%d %H:%M:%S"),
                mastery=round((old.get("mastery", 0) + level / 5) * .5, 3),
            ).model_dump()
            progress[qid] = {**row, "applied_attempt_ids": [*old.get("applied_attempt_ids", []), attempt_id]}
        if not mode:
            continue
        report_id = f"{goal_id}_{event:02d}"
        report_ids.append(report_id)
        def average(values):
            return round(sum(values) / len(values), 1)

        missing = list(dict.fromkeys(gap for item in report_questions for gap in item.missing_points))
        report = InterviewReport(
            report_id=report_id, session_id=report_id, user_id=user_id, goal_id=goal_id, mode=mode,
            question_count=len(report_questions), answered_count=len(report_questions),
            overall_level=average([item.overall_level for item in report_questions]),
            scores={key: average([item.scores[key] for item in report_questions]) for key in SCORE_KEYS},
            strengths=["示例训练报告（所有回答与评分均为样例）",
                       *list(dict.fromkeys(value for item in report_questions for value in item.strengths))],
            missing_points=missing, question_results=report_questions,
            study_recommendations=[f"复练原题：{gap}" for gap in missing], plan_adjustment_points=missing,
            created_at=occurred.isoformat(),
        )
        session = InterviewSession(
            session_id=report_id, user_id=user_id, goal_id=goal_id, mode=mode, phase="completed",
            question_count=report.question_count, question_round=report.answered_count, report_id=report_id,
            question_ids=[item.question_id for item in report_questions],
            answers=[item.model_dump(include={"question_id", "question", "answer"}) for item in report_questions],
            evaluations=[{**item.scores, "overall_level": item.overall_level, "strengths": item.strengths,
                          "missing_points": item.missing_points} for item in report_questions],
        )
        files[Path("interview_reports") / f"{report_id}.json"] = _text(report.model_dump())
        files[Path("interview_sessions") / f"{report_id}.json"] = _text(session.model_dump())
    files[Path("interview_goal_progress") / f"{user_id}.json"] = _text({"schema_version": 2, "goals": {goal_id: progress}})
    steps = [
        "完成三题能力诊断，找出检索、工具参数和架构取舍的初始缺口。",
        "练习 ReAct 与固定工作流的选择，补上权限边界和断点恢复。",
        "定位 RAG 错误发生在哪一层，用固定题做三组对照。",
        "用两道错题复练上下文窗口与 Agent 效果评估，补上可复现指标。",
        "完成一轮限时模拟，逐题复盘，保留未解风险和追问。",
    ]
    start = (now - timedelta(days=12)).date().isoformat()
    files[Path("notes/task") / f"{goal_id}.json"] = _text({
        "task_id": goal_id, "startDate": start, "totalDays": 26, "progress": 40,
        "overallSummary": "示例计划（非真实个人记录）：先建立基线，再通过原题复练验证最近的作答缺口。",
        "coreKnowledge": ["Agent 架构", "工具权限", "检索证据与评测"],
        "plan": steps, "planChecklist": {str(i): i < 2 for i in range(len(steps))},
    })
    files[Path("notes/task") / f"{goal_id}.md"] = (
        "# 演示学习笔记（虚构样例）\n\n"
        "目标：用虚构的客服知识库项目准备 Agent 应用工程面试。所有作答、评分和进度均只供演示。\n\n"
        "- 下一步：用同一个检索问题分别做无证据、实际检索和人工证据三组对照。\n"
        "- 优先复练：上下文硬约束、评测指标归因，以及多智能体的退出条件。\n"
    ).encode()
    task = {
        "id": goal_id, "title": "示例团队 · AI Agent 应用工程师（演示）", "icon": "🧪", "status": "active",
        "kind": "interview_goal", "target_role": "AI Agent 应用工程师（演示）", "target_companies": ["示例团队"],
        "interview_date": (now + timedelta(days=14)).date().isoformat(), "experience_level": "intermediate",
        "created_at": start + "T09:00:00", "updated_at": start + "T09:00:00", "resume_id": None,
    }
    return task, files, {
        "goal_id": goal_id, "attempts": sum(item["attempts"] for item in progress.values()),
        "questions": len(progress), "study_days": len(ACTIVITY), "reports": len(report_ids), "report_ids": report_ids,
        "mock_reports": sum(mode == "mock" for _, mode, _ in ACTIVITY), "favorites": len(spec["favorites"]),
        "plan_steps": len(steps), "now_due": sum(row["next_review_at"] <= now.strftime("%Y-%m-%d %H:%M:%S") for row in progress.values()),
        "wrong": sum(bool(row["missing_points"]) for row in progress.values()),
    }


def _protected_path(root: Path, relative: Path) -> Path:
    for parent in [relative, *relative.parents]:
        if (root / parent).is_symlink():
            raise SeedError("工作区储存包含符号链接，不执行演示写入。")
    return root / relative


def _stage(path: Path, data: bytes, mode: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".local-demo-", delete=False) as tmp:
        staged = Path(tmp.name)
        try:
            os.fchmod(tmp.fileno(), mode)
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
        except BaseException:
            staged.unlink(missing_ok=True)
            raise
    return staged


def _labeled(item: dict, task: dict) -> bool:
    return (item.get("id") == task["id"] and item.get("kind") == "interview_goal" and
            "演示" in item.get("title", ""))


def install(memory_root: Path, task: dict, files: dict[Path, bytes], *, apply: bool) -> str:
    index = _protected_path(memory_root, INDEX)
    if not apply:
        return "preview_only"
    # Local lock serializes even two concurrent seed invocations; publication
    # also verifies index bytes immediately before the one atomic replace.
    lock_path = _protected_path(memory_root, Path(".local-showcase-v1.lock"))
    memory_root.mkdir(parents=True, exist_ok=True)
    with os.fdopen(os.open(lock_path, os.O_RDONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600), "r") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        before = index.read_bytes() if index.exists() else None
        prior = json.loads(before) if before is not None else []
        if not isinstance(prior, list) or any(not isinstance(item, dict) for item in prior):
            raise SeedError("任务索引格式无法识别；未写入。")
        duplicates = [item for item in prior if item.get("id") == task["id"]]
        paths = {_protected_path(memory_root, key): data for key, data in files.items()}
        if duplicates:
            if len(duplicates) == 1 and _labeled(duplicates[0], task) and all(p.is_file() for p in paths):
                return "already_installed"
            raise SeedError("演示 ID 已存在但内容不完整或不属于已标记样例；不会覆盖。")
        if any(p.exists() for p in paths):
            raise SeedError("发现未发布样例文件；不会覆盖或清理未知数据。")
        # Append the new demo behind every real goal. Also age its sort key
        # behind existing tasks so older frontend instances keep their default.
        old_dates = [x["updated_at"] for x in prior if isinstance(x.get("updated_at"), str)]
        if old_dates:
            task = {**task, "updated_at": min([task["updated_at"], *old_dates])}
        raw = before.rstrip() if before is not None else b"[]"
        suffix = before[len(raw):] if before is not None else b""
        merged = raw[:-1] + (b"," if prior else b"") + b"\n" + _text(task) + b"\n]" + suffix
        assert json.loads(merged) == [*prior, task]
        staged: dict[Path, Path] = {}
        made: list[Path] = []
        try:
            for path, data in paths.items():
                staged[path] = _stage(path, data, 0o600)
            mode = stat.S_IMODE(index.stat().st_mode) if before is not None else 0o600
            staged[index] = _stage(index, merged, mode)
            for path in paths:
                # Atomic create, not replace: a concurrently created record
                # is never touched or silently reused.
                os.link(staged[path], path)
                made.append(path)
            if (index.read_bytes() if index.exists() else None) != before:
                raise SeedError("任务索引有并发修改；已中止演示发布，无需覆盖其他目标。")
            if before is None:
                os.link(staged[index], index)
            else:
                os.replace(staged[index], index)
        except BaseException:
            # If interrupted just after publishing the index, leave the
            # already-visible fixture intact rather than orphaning the goal.
            current = json.loads(index.read_bytes()) if index.is_file() else []
            visible = isinstance(current, list) and any(
                isinstance(item, dict) and item.get("id") == task["id"] for item in current
            )
            if not visible:
                for path in reversed(made):
                    if path.read_bytes() == paths[path]:
                        path.unlink()
            raise
        finally:
            for temp in staged.values():
                temp.unlink(missing_ok=True)
    return "installed"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Install this one labeled demo once.")
    parser.add_argument("--memory-root", type=Path, default=ROOT / "memory")
    parser.add_argument("--knowledge-db", type=Path)
    args = parser.parse_args()
    repo = ROOT
    storage = args.memory_root.absolute()
    db = args.knowledge_db.absolute() if args.knowledge_db else _db_path(repo)
    fixture = _json(repo / SPEC)
    sys.path.insert(0, str(repo))
    # Application modules default to loading a relative .env on import. Load
    # schemas from an empty temporary directory, not the user's project config.
    with tempfile.TemporaryDirectory(prefix="interviewtutor-showcase-schema-") as work:
        original = Path.cwd()
        os.chdir(work)
        try:
            task, files, summary = build_fixture(fixture, _catalog(db), datetime.now())
        finally:
            os.chdir(original)
    status = install(storage, task, files, apply=args.apply)
    print(json.dumps({"status": status, **(summary if status != "already_installed" else {"goal_id": task["id"]})}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (SeedError, OSError, ValueError, sqlite3.Error):
        # Don't serialize pre-existing goal data or backing-store exception text.
        error = sys.exc_info()[1]
        print(str(error) if isinstance(error, SeedError) else "读取或安全写入演示资料失败；未覆盖已有目标。", file=sys.stderr)
        raise SystemExit(1)
