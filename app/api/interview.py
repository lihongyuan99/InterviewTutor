"""面试训练 API 路由。

提供刷题训练闭环的接口（Handoff §12）：
- POST /interview/start    开始训练，返回题目（不含答案）
- POST /interview/answer   提交作答，返回结构化评分 + 追问
- POST /interview/review   展示高手答与复盘反馈
- POST /interview/ask      学习模式（RAG 问答，带引用）
- GET  /interview/progress 查看学习进度与复习队列
"""

import asyncio
import json
import logging
from typing import Literal
import os

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from app.core.llm_factory import ModelConfigurationError
from app.core.tutor_options import TutorOptions, tutor_catalog, validate_tutor_options
from app.interview.models import AnswerRequest, StartRequest
from app.interview import learn, workflow
from app.interview.report_store import get_report, list_reports
from app.knowledge.snapshot import snapshot_manager

router = APIRouter()
logger = logging.getLogger(__name__)

@router.post("/start")
async def start(request: StartRequest):
    if request.snapshot_id and not request.question_id:
        raise HTTPException(422, "指定题库版本时必须指定练习题。")
    if request.question_id and request.mode != "practice":
        raise HTTPException(422, "仅专项刷题支持指定题目")
    try:
        return await workflow.start_session(request)
    except workflow.QuestionUnavailableError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/answer")
async def answer(request: AnswerRequest):
    try:
        return await workflow.submit_answer(request)
    except workflow.SubmissionConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except workflow.GradingUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc


@router.post("/review")
async def review(request: dict):
    session_id = request.get("session_id", "")
    return await workflow.review(session_id)


@router.get("/session/{session_id}")
async def get_session(session_id: str):
    result = workflow.get_session_view(session_id)
    if not result:
        raise HTTPException(status_code=404, detail="会话不存在或已过期")
    return result


@router.post("/session/end")
async def end_session(request: dict):
    session_id = str(request.get("session_id") or "")
    if not session_id:
        raise HTTPException(status_code=400, detail="缺少 session_id")
    async with workflow.session_action(session_id):
        return workflow.end_session(session_id)


@router.post("/ask")
async def ask(request: dict):
    query = request.get("query", "")
    dimension = request.get("dimension")
    return await learn.ask(query, dimension=dimension)


class LearnModelSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str = Field(pattern=r"^[a-f0-9]{32}$")
    model_id: str = Field(min_length=1, max_length=200)


class LearnRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=4000)
    dimension: str | None = Field(default=None, max_length=100)
    goal_id: str | None = Field(default=None, max_length=128)
    question_id: str | None = Field(default=None, min_length=1, max_length=180)
    snapshot_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-][A-Za-z0-9._-]{0,127}$")
    source_file: str | None = Field(default=None, max_length=350)
    model_selection: LearnModelSelection | None = None
    evidence_mode: Literal["standard", "focused"] = "standard"


@router.get("/ask/options")
async def ask_options():
    catalog = await tutor_catalog()
    return {"revision": catalog.revision, "default_model": catalog.default_model, "exact_questions": True, "focused_evidence": True,
            "models": [{"id": model.id, "name": model.name} for model in catalog.models]}


@router.post("/ask/stream")
async def ask_stream(request: LearnRequest):
    """Knowledge Q&A, with a model override restricted to this answer."""
    if not request.query.strip():
        raise HTTPException(422, "请输入要学习的问题。")
    exact_question = None
    if request.question_id:
        try:
            question, pinned_id = await asyncio.to_thread(
                learn.resolve_exact_question, request.question_id, request.snapshot_id,
            )
        except FileNotFoundError as exc:
            raise HTTPException(410, "所选题库版本已不可用，请返回题库重新选题。") from exc
        if not question or (request.source_file and question.source_file != request.source_file):
            raise HTTPException(404, "该版本没有这道题，请返回题库重新选题。")
        exact_question = (question, pinned_id)
    elif request.snapshot_id:
        try:
            snapshot_manager.resolve(request.snapshot_id)
        except FileNotFoundError as exc:
            raise HTTPException(410, "所选题库版本已不可用，请返回题库重新选题。") from exc
    model = None
    if request.model_selection:
        try:
            model = await validate_tutor_options(TutorOptions(**request.model_selection.model_dump()))
        except ValueError as exc:
            raise HTTPException(409, detail=str(exc)) from exc

    async def event_stream():
        try:
            async for event in learn.ask_stream(
                request.query, dimension=request.dimension, model_selection=model,
                exact_question=exact_question, snapshot_id=request.snapshot_id, source_file=request.source_file,
                evidence_mode=request.evidence_mode,
            ):
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
        except FileNotFoundError:
            message = "所选题库版本已不可用，请返回题库重新选题。"
            yield f"data: {json.dumps({'type': 'error', 'message': message}, ensure_ascii=False)}\n\n"
        except ModelConfigurationError as exc:
            yield f"data: {json.dumps({'type': 'error', 'message': str(exc)}, ensure_ascii=False)}\n\n"
        except Exception as exc:
            logger.warning("Knowledge answer interrupted: %s", type(exc).__name__)
            message = "讲解没完成。请重试，或在高级设置检查模型服务。"
            yield f"data: {json.dumps({'type': 'error', 'message': message}, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/source")
async def read_source(
    source_file: str,
    question: str = "",
    snapshot_id: str = "",
):
    """读取学习模式引用来源对应的知识文件完整内容（Markdown）。

    仅允许读取知识库目录内的 .md 文件，防止路径穿越。
    可选传入 ``question``（题目文本），用于定位该题目在文件中的位置，
    返回 ``heading``（匹配到的标题文本）与 ``heading_index``（第几道题，从 0 开始）。
    """
    if not source_file:
        raise HTTPException(status_code=400, detail="缺少 source_file 参数")

    try:
        snapshot = snapshot_manager.resolve(snapshot_id or None)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    # 拼接并归一化路径，确保落在该快照的知识目录内。
    root = snapshot.source_dir.resolve()
    target = (root / source_file).resolve()
    if not str(target).startswith(str(root) + os.sep) and target != root:
        raise HTTPException(status_code=403, detail="非法的来源文件路径")

    if not target.is_file() or target.suffix.lower() != ".md":
        raise HTTPException(status_code=404, detail="来源文件不存在")

    try:
        content = target.read_text(encoding="utf-8")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"读取来源文件失败：{str(e)}")

    # 定位目标题目在文件中的位置（用于前端滚动定位）
    import re as _re
    _q_title_re = _re.compile(r"^(#{2,3})\s+Q[：:]\s*(.*)$")
    heading = ""
    heading_index = -1
    if question:
        q = question.strip()
        idx = 0
        for line in content.splitlines():
            m = _q_title_re.match(line.strip())
            if m:
                title_text = m.group(2).strip()
                if title_text and (title_text == q or q.startswith(title_text) or title_text.startswith(q)):
                    heading = line.strip()
                    heading_index = idx
                    break
                idx += 1

    return {
        "source_file": source_file,
        "snapshot_id": snapshot.snapshot_id,
        "content": content,
        "heading": heading,
        "heading_index": heading_index,
    }


@router.get("/progress")
async def progress(
    user_id: str = "local_user",
    limit: int = 20,
    goal_id: str | None = None,
):
    return workflow.get_progress(user_id=user_id, limit=limit, goal_id=goal_id)


@router.get("/reports")
async def reports(user_id: str = "local_user", goal_id: str | None = None):
    return {
        "goal_id": goal_id,
        "reports": [item.model_dump() for item in list_reports(user_id=user_id, goal_id=goal_id)],
    }


@router.get("/reports/{report_id}")
async def report(report_id: str):
    result = get_report(report_id)
    if not result:
        raise HTTPException(status_code=404, detail="面试报告不存在")
    return result.model_dump()
