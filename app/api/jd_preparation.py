"""Fixed-step local JD prep; one metadata-only model call requires explicit consent."""

from typing import Annotated, Literal, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from starlette.concurrency import run_in_threadpool

from app.api.prep_workspace import Approval, Goal, Key, _goal
from app.prep import jd_advice, jd_runs, store

router = APIRouter(prefix="/goals/{goal_id}/prep/jd-runs", dependencies=[Depends(_goal)])
Reference = Annotated[str, StringConstraints(pattern=r"^[JR][1-6]$")]


class StartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resume_id: Key
    jd_id: Key
    operation_id: UUID


class AdvanceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision: int = Field(ge=0, le=4, strict=True)


class ConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approval: Approval
    consent: Literal[True]


class AdviceRequest(AdvanceRequest):
    consent: Literal[True]


class Checkpoint(BaseModel):
    step: Literal["evidence", "questions", "draft", "confirmed"]
    at: str
    trace: dict[str, Any] | None = None


class RunSummary(BaseModel):
    id: Key
    version: int
    workflow_version: int
    created_at: str
    resume_id: Key
    jd_id: Key
    snapshot_id: str
    revision: int
    next_step: jd_runs.Step | None
    status: Literal["active", "draft", "confirmed", "stale"]
    events: list[Checkpoint]


class RunResult(RunSummary):
    blocked_reason: str | None = None
    sources: dict[str, str] | None = None
    evidence: list[dict[str, Any]] | None = None
    questions: dict[str, Any] | None = None
    draft: dict[str, Any] | None = None
    receipt: dict[str, Any] | None = None
    failures: list[dict[str, Any]] = Field(default_factory=list)


class ChooseResult(jd_advice.Advice):
    executed: bool
    run: RunResult | None = None


def _call(action, *args):
    try:
        return action(*args)
    except store.PrepError as exc:
        raise HTTPException(exc.status, str(exc), headers={"Cache-Control": "no-store"}) from exc


@router.get("", response_model=list[RunSummary])
def list_runs(goal_id: Goal):
    return _call(jd_runs.list_runs, goal_id)


@router.post("", status_code=201, response_model=RunResult)
def start_run(goal_id: Goal, request: StartRequest):
    return _call(jd_runs.start, goal_id, request.resume_id, request.jd_id, str(request.operation_id))


@router.get("/{run_id}", response_model=RunResult)
def read_run(goal_id: Goal, run_id: Key):
    return _call(jd_runs.read, goal_id, run_id)


@router.post("/{run_id}/steps/{phase}", response_model=RunResult)
def run_step(goal_id: Goal, run_id: Key, phase: jd_runs.Step, request: AdvanceRequest):
    return _call(jd_runs.advance, goal_id, run_id, request.revision, phase)


@router.post("/{run_id}/confirm", response_model=RunResult)
def confirm_run(goal_id: Goal, run_id: Key, request: ConfirmRequest):
    return _call(jd_runs.confirm, goal_id, run_id, request.approval)


@router.post("/{run_id}/replay")
def replay_run(goal_id: Goal, run_id: Key):
    return _call(jd_runs.replay, goal_id, run_id)


@router.post("/{run_id}/choose-next", response_model=ChooseResult)
async def choose_next(goal_id: Goal, run_id: Key, request: AdviceRequest):
    # The model returns a fixed choice. The route owns all actions,
    # validates the same revision again, and never calls plan confirmation.
    with jd_advice.claim(goal_id, run_id) as acquired:
        if not acquired:
            raise HTTPException(409, "已在为该步骤选择动作，请等待。")
        meta = await run_in_threadpool(_call, jd_runs.advice_metadata, goal_id, run_id, request.revision)
        decision = await jd_advice.suggest(meta)
        if decision.suggestion == "ask_user":
            await run_in_threadpool(_call, jd_runs.advice_metadata, goal_id, run_id, request.revision)
            return {**decision.model_dump(), "executed": False}
        try:
            result = await run_in_threadpool(
                jd_runs.advance, goal_id, run_id, request.revision, meta.phase,
                selected_by="model" if decision.provider_used else "local_fallback",
            )
        except store.PrepError as exc:
            raise HTTPException(exc.status, str(exc), headers={"Cache-Control": "no-store"}) from exc
        return {**decision.model_dump(), "executed": True, "run": result}


@router.get("/{run_id}/citations/{reference}")
def read_citation(goal_id: Goal, run_id: Key, reference: Reference):
    return _call(jd_runs.citation, goal_id, run_id, reference)
