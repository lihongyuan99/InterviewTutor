"""Bounded, offline capabilities for an explicitly scoped JD preparation run."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from queue import Empty, Queue
import sqlite3
from threading import BoundedSemaphore, Thread
import time
from typing import Annotated, Callable, Literal, Mapping
from urllib.parse import quote, urlencode

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, ValidationError

from app.knowledge.snapshot import KnowledgeSnapshot
from app.prep import pack, store

Step = Literal["evidence", "questions", "draft"]
STEPS = ("evidence", "questions", "draft")
_TOOLS = {"evidence": "selected_material_evidence", "questions": "frozen_question_lookup", "draft": "staged_plan_draft"}
_ERROR = {
    "invalid_scope": ("材料、目标或固定题库与本轮备战不一致。请重新选择后开始。", 409),
    "ineligible_step": ("前置步骤尚未完成。请先刷新并继续当前步骤。", 409),
    "no_requirements": ("所选 JD 没有可识别的岗位要求。请补充职责或任职要求后开始新版本。", 422),
    "needs_user": ("选定材料的直接证据不足。请补充 JD 或简历；也可以保留缺口，用本地流程继续。", 409),
    "bank_unavailable": ("固定的题库暂不可用。不会用其他版本或编造题目替代。", 503),
    "invalid_result": ("本次工具输出无法核对来源，未保存。", 422),
    "budget_exceeded": ("本次工具超过本地处理上限，未保存。请缩小材料范围或稍后重试。", 503),
}
Code = Literal["invalid_scope", "ineligible_step", "no_requirements", "needs_user", "bank_unavailable",
               "invalid_result", "budget_exceeded"]
Strategy = Literal["continue_partial", "ask_user"]
MaterialId = Annotated[str, StringConstraints(strict=True, pattern=r"^[a-f0-9]{32}$")]
GoalId = Annotated[str, StringConstraints(strict=True, pattern=r"^[A-Za-z0-9_-]{1,128}$")]
SnapshotId = Annotated[str, StringConstraints(strict=True, pattern=r"^[A-Za-z0-9_-][A-Za-z0-9._-]{0,127}$")]
QuestionId = Annotated[str, StringConstraints(strict=True, pattern=r"^[\w-]{1,160}$")]
Digest = Annotated[str, StringConstraints(strict=True, pattern=r"^[a-f0-9]{64}$")]
Reference = Annotated[str, StringConstraints(strict=True, pattern=r"^[JR][1-6]$")]
Position = Annotated[int, Field(strict=True, ge=0, le=64_000)]
Keyword = Annotated[str, StringConstraints(strict=True, min_length=1, max_length=32)]
_QUESTIONS_PARTIAL = "冻结题库里与这些要求匹配的原题不足 3 道，未补写题目。"
_QUESTIONS_EVIDENCE = "所选材料的直接证据不足；原题仅对应 JD 中识别出的要求，不代表已具备相关经历。"


class ToolFailure(store.PrepError):
    def __init__(self, code: Code):
        self.code = code
        super().__init__(*_ERROR[code])


class FrozenRecord(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class Scope(FrozenRecord):
    goal_id: GoalId
    resume_id: MaterialId
    jd_id: MaterialId
    snapshot_id: SnapshotId


class Excerpt(FrozenRecord):
    location: Annotated[str, StringConstraints(min_length=1, max_length=140)]
    text: Annotated[str, StringConstraints(min_length=1, max_length=180)]
    section_index: Position
    chunk_index: Position


class ResumeExcerpt(Excerpt):
    id: Reference
    end_chunk_index: Position | None = None


class Evidence(FrozenRecord):
    id: Reference
    requirement: Excerpt
    evidence: ResumeExcerpt | None
    keywords: list[Keyword] = Field(max_length=5)
    missing_keywords: list[Keyword] = Field(max_length=5)
    evidence_disposition: Literal["candidate", "limited", "explicit_gap", "not_found"] | None = None


class OriginalQuestion(FrozenRecord):
    question_id: QuestionId
    question: Annotated[str, StringConstraints(min_length=1, max_length=4000)]
    dimension: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    source_file: Annotated[str, StringConstraints(min_length=1, max_length=350)]
    snapshot_id: SnapshotId
    href: Annotated[str, StringConstraints(min_length=1, max_length=1200)]
    kind: Literal["matched"]


class Questions(FrozenRecord):
    requested: Literal[3]
    items: list[OriginalQuestion] = Field(max_length=3)
    explanation: Annotated[str, StringConstraints(max_length=200)] | None


class DraftAction(FrozenRecord):
    text: Annotated[str, StringConstraints(min_length=1, max_length=260)]
    refs: list[Reference] = Field(max_length=2)
    question_id: QuestionId | None = None


class Draft(FrozenRecord):
    base: Digest
    approval: Digest
    additions: list[DraftAction] = Field(max_length=5)
    existing_count: Annotated[int, Field(ge=0, le=10_000)]


class StrategyInput(FrozenRecord):
    """The only input allowed to leave the tool runner for strategy selection."""

    phase: Literal["questions"] = "questions"
    allowed: tuple[Literal["continue_partial"], Literal["ask_user"]] = ("continue_partial", "ask_user")
    requirement_count: Annotated[int, Field(ge=1, le=6)]
    matched_count: Annotated[int, Field(ge=0, le=6)]
    topic_count: Annotated[int, Field(ge=0, le=30)]


class StrategyDecision(FrozenRecord):
    action: Strategy


class TraceEvent(FrozenRecord):
    step: Step
    tool: Literal["selected_material_evidence", "frozen_question_lookup", "staged_plan_draft"]
    status: Literal["ok", "partial", "abstained"]
    count: Annotated[int, Field(ge=0, le=6)]
    attempts: Literal[1] = 1
    strategy: Literal["offline", "continue_partial", "selector_fallback"] = "offline"


@dataclass(frozen=True)
class StepOutcome:
    result: list[dict] | dict
    event: TraceEvent


@dataclass
class _Budget:
    """Cooperative deadlines in local loops/SQLite; no work retry or plan writes."""

    seconds: float = 3
    _until: float = field(init=False)

    def __post_init__(self):
        self._until = time.monotonic() + self.seconds

    def check(self) -> None:
        if time.monotonic() >= self._until:
            raise ToolFailure("budget_exceeded")

    def remaining(self) -> float:
        self.check()
        return max(0.0, self._until - time.monotonic())


# One optional, server-only strategy attempt with no queued retry. A stuck
# selector consumes its one slot, not the workflow or additional worker slots.
StrategySelector = Callable[[StrategyInput], object]
_DRAFT_FN = Callable[[list[dict], dict], object]
_SELECTOR_SLOT = BoundedSemaphore(1)
_SELECTOR_SECONDS = 0.2
_EVIDENCE = TypeAdapter(Annotated[list[Evidence], Field(min_length=1, max_length=6)])
_MAX_OUTPUT = 48 * 1024
_MATERIAL_TEXT_LIMIT = 64_000
_MATERIAL_SECTION_LIMIT = 4096


def _select_strategy(meta: StrategyInput, selector: StrategySelector | None, budget: _Budget) -> str:
    if selector is None:
        return "continue_partial"
    if not _SELECTOR_SLOT.acquire(blocking=False):
        return "selector_fallback"
    result: Queue[object] = Queue(maxsize=1)

    def select():
        try:
            suggestion = selector(meta)
            # Never project or serialize an arbitrary provider response.
            if isinstance(suggestion, StrategyDecision):
                decision = suggestion.action
            elif (type(suggestion) is dict and len(suggestion) == 1 and
                  type(suggestion.get("action")) is str and len(suggestion["action"]) <= 16):
                decision = StrategyDecision.model_validate(suggestion).action
            else:
                decision = None
            result.put_nowait(decision)
        except Exception:
            result.put_nowait(None)
        finally:
            _SELECTOR_SLOT.release()

    worker = Thread(target=select, name="jd-prep-strategy", daemon=True)
    try:
        worker.start()
    except RuntimeError:
        _SELECTOR_SLOT.release()
        return "selector_fallback"
    try:
        chosen = result.get(timeout=min(_SELECTOR_SECONDS, budget.remaining()))
    except Empty:
        return "selector_fallback"
    if chosen == "ask_user":
        raise ToolFailure("needs_user")
    return "continue_partial" if chosen == "continue_partial" else "selector_fallback"


def _validate_scope(scope: Scope, documents: tuple[dict, dict], snapshot: KnowledgeSnapshot, budget: _Budget):
    if (not isinstance(scope, Scope) or not isinstance(snapshot, KnowledgeSnapshot)
            or scope.snapshot_id != snapshot.snapshot_id or scope.resume_id == scope.jd_id
            or len(documents) != 2):
        raise ToolFailure("invalid_scope")
    for doc, kind, expected in zip(documents, ("resume", "jd"), (scope.resume_id, scope.jd_id)):
        if not isinstance(doc, dict) or doc.get("id") != expected or doc.get("kind") != kind:
            raise ToolFailure("invalid_scope")
        sections = doc.get("sections")
        if not isinstance(sections, list) or not sections or len(sections) > _MATERIAL_SECTION_LIMIT:
            raise ToolFailure("budget_exceeded")
        chars = 0
        for part in sections:
            budget.check()
            if (not isinstance(part, dict) or not isinstance(part.get("text"), str) or
                    not isinstance(part.get("location"), str) or not 1 <= len(part["location"]) <= 140):
                raise ToolFailure("invalid_result")
            chars += len(part["text"])
            if chars > _MATERIAL_TEXT_LIMIT:
                raise ToolFailure("budget_exceeded")


def _validate_evidence(raw: object, documents: tuple[dict, dict], budget: _Budget) -> list[dict]:
    rows = _EVIDENCE.validate_python(raw)
    known_terms = {aliases[0] for aliases in pack.SKILLS}
    chunks: dict[tuple[int, int], list[str]] = {}

    def cite(excerpt: Excerpt, doc_index: int, limit: int):
        budget.check()
        if excerpt.section_index >= len(documents[doc_index]["sections"]):
            raise ToolFailure("invalid_result")
        section = documents[doc_index]["sections"][excerpt.section_index]
        key = (doc_index, excerpt.section_index)
        if key not in chunks:
            chunks[key] = pack._source_chunks(section["text"])
        lines = chunks[key]
        if excerpt.location != section["location"] or excerpt.chunk_index >= len(lines):
            raise ToolFailure("invalid_result")
        end = excerpt.end_chunk_index if isinstance(excerpt, ResumeExcerpt) else None
        try:
            line = (lines[excerpt.chunk_index] if end is None else
                    pack._source_span(section["text"], excerpt.chunk_index, end)).strip(" \t#-*•>.")
        except ValueError as exc:
            raise ToolFailure("invalid_result") from exc
        if excerpt.text != pack._safe_excerpt(line, limit):
            raise ToolFailure("invalid_result")

    for i, row in enumerate(rows, 1):
        if (row.id != f"J{i}" or not set(row.missing_keywords) <= set(row.keywords) <= known_terms
                or len(set(row.keywords)) != len(row.keywords)):
            raise ToolFailure("invalid_result")
        cite(row.requirement, 1, 180)
        if row.evidence_disposition is not None and (row.evidence_disposition == "candidate") != (row.evidence is not None):
            raise ToolFailure("invalid_result")
        if row.evidence is not None:
            if row.evidence.id != f"R{i}":
                raise ToolFailure("invalid_result")
            cite(row.evidence, 0, 146)
    return [row.model_dump(mode="json", exclude_unset=True) for row in rows]


def _validate_questions(raw: object, scope: Scope, snapshot: KnowledgeSnapshot, budget: _Budget):
    output = Questions.model_validate(raw)
    ids: set[str] = set()
    for item in output.items:
        query = urlencode({"question_id": item.question_id, "snapshot_id": scope.snapshot_id})
        if (item.snapshot_id != scope.snapshot_id or item.question_id in ids
                or item.href != f"/goals/{quote(scope.goal_id, safe='')}/practice?{query}"):
            raise ToolFailure("invalid_result")
        ids.add(item.question_id)
    if ids:
        try:
            with pack._bounded_question_db(snapshot, budget.check) as db:
                actual = {row[0]: tuple(row[1:]) for row in db.execute(
                    "SELECT id, question, dimension, source_file FROM knowledge WHERE id IN ({})".format(
                        ",".join("?" for _ in ids)), sorted(ids))}
        except sqlite3.Error as exc:
            budget.check()
            raise ToolFailure("bank_unavailable") from exc
        if any(actual.get(item.question_id) != (item.question, item.dimension, item.source_file) for item in output.items):
            raise ToolFailure("invalid_result")
    return output.model_dump(mode="json")


def _validate_draft(raw: object, evidence: list[dict], questions: dict):
    draft = Draft.model_validate(raw)
    allowed_actions = {(item["text"], tuple(item["refs"])) for item in pack.local_actions(evidence)[:2]}
    allowed_questions = {item["question_id"]: "练习原题：" + item["question"][:180] for item in questions["items"]}
    seen: set[str] = set()
    for item in draft.additions:
        good = ((item.text, tuple(item.refs)) in allowed_actions if item.question_id is None
                else not item.refs and allowed_questions.get(item.question_id) == item.text)
        if not good or item.text in seen:
            raise ToolFailure("invalid_result")
        seen.add(item.text)
    # Preserve the existing digest payload: absent question_id stays absent.
    return draft.model_dump(mode="json", exclude_none=True)


def execute(*, scope: Scope, phase: Step, checkpoints: Mapping[str, object], documents: tuple[dict, dict],
            snapshot: KnowledgeSnapshot, build_draft: _DRAFT_FN,
            selector: StrategySelector | None = None) -> StepOutcome:
    """Run exactly one pending capability; the host commits only a validated result."""
    if phase not in STEPS or set(checkpoints) != set(STEPS[:STEPS.index(phase)]):
        raise ToolFailure("ineligible_step")
    budget = _Budget()
    _validate_scope(scope, documents, snapshot, budget)
    strategy = "offline"
    status = "ok"
    try:
        if phase == "evidence":
            try:
                raw = pack._evidence(*documents, check=budget.check)
            except ToolFailure:
                raise
            except store.PrepError as exc:
                raise ToolFailure("no_requirements") from exc
            value = _validate_evidence(raw, documents, budget)
            count = len(value)
            status = "partial" if any(row["evidence"] is None for row in value) else "ok"
        elif phase == "questions":
            evidence = _validate_evidence(checkpoints["evidence"], documents, budget)
            matched = sum(row["evidence"] is not None for row in evidence)
            topics = len({word for row in evidence for word in row["keywords"]})
            limited = not matched or not topics
            if limited:
                strategy = _select_strategy(StrategyInput(
                    requirement_count=len(evidence), matched_count=matched, topic_count=topics), selector, budget)
            try:
                items = pack._questions(scope.goal_id, evidence, snapshot=snapshot, check=budget.check) if topics else []
            except ToolFailure:
                raise
            except pack.QuestionSearchLimit as exc:
                raise ToolFailure("budget_exceeded") from exc
            except store.PrepError as exc:
                raise ToolFailure("bank_unavailable") from exc
            count = len(items)
            value = _validate_questions({"requested": 3, "items": items,
                "explanation": _QUESTIONS_PARTIAL if count < 3 else _QUESTIONS_EVIDENCE if limited else None},
                scope, snapshot, budget)
            status = "abstained" if not count else "partial" if count < 3 or limited else "ok"
        else:
            evidence = _validate_evidence(checkpoints["evidence"], documents, budget)
            questions = _validate_questions(checkpoints["questions"], scope, snapshot, budget)
            value = _validate_draft(build_draft(evidence, questions), evidence, questions)
            count = len(value["additions"])
            incomplete = questions["explanation"] or any(row["evidence"] is None for row in evidence)
            status = "abstained" if not count else "partial" if incomplete else "ok"
    except (ValidationError, TypeError, OverflowError, UnicodeError) as exc:
        raise ToolFailure("invalid_result") from exc
    budget.check()
    if len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()) > _MAX_OUTPUT:
        raise ToolFailure("budget_exceeded")
    return StepOutcome(value, TraceEvent(step=phase, tool=_TOOLS[phase], status=status, count=count, strategy=strategy))
