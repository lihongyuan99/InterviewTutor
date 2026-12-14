"""Explicit, metadata-only next-step selection; never holds a tool capability."""

import asyncio
import logging
from contextlib import contextmanager
from threading import Lock
from typing import Literal

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, ConfigDict, Field

from app.core.llm_factory import create_chat_model

logger = logging.getLogger(__name__)

Phase = Literal["evidence", "questions", "draft"]
Choice = Literal["continue", "ask_user"]
TIMEOUT_SECONDS = 3.5
_in_flight: set[tuple[str, str]] = set()
_guard = Lock()


class AdviceMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    phase: Phase
    completed_steps: int = Field(ge=0, le=2)
    requirements_found: int = Field(ge=0, le=6)
    direct_resume_evidence: int = Field(ge=0, le=6)
    original_questions: int = Field(ge=0, le=3)


class ModelChoice(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    choice: Choice


class Advice(BaseModel):
    phase: Phase
    suggestion: Choice
    provider_used: bool


@contextmanager
def claim(goal: str, run: str):
    key = (goal, run)
    with _guard:
        acquired = key not in _in_flight and len(_in_flight) < 4
        if acquired:
            _in_flight.add(key)
    try:
        yield acquired
    finally:
        if acquired:
            with _guard:
                _in_flight.discard(key)


POLICY = (
    "你只为一个固定的求职备战流程选择接下来的一步。输入只有已核验的阶段和数量。"
    "continue 表示只继续一个当前可用的本机备战步骤；ask_user 表示应先补材料或证据，不执行步骤。"
    "直接简历证据很少时可要求补充；尚未执行提取证据时可以继续提取。"
    "没有任何工具权限，不能确认、写计划、接收其他信息，也不要返回理由或自由文本。"
)


def _local(meta: AdviceMetadata) -> Choice:
    if meta.phase != "evidence" and meta.requirements_found > 0 and meta.direct_resume_evidence == 0:
        return "ask_user"
    return "continue"


async def suggest(meta: AdviceMetadata) -> Advice:
    """One optional bounded call through the configured adapter. Caller must obtain consent."""
    async def choose():
        model = await asyncio.to_thread(create_chat_model, role="router", max_tokens=96, max_retries=0)
        return await model.with_structured_output(ModelChoice).ainvoke([
            SystemMessage(content=POLICY),
            HumanMessage(content=meta.model_dump_json()),
        ])

    try:
        choice = await asyncio.wait_for(choose(), timeout=TIMEOUT_SECONDS)
        if isinstance(choice, ModelChoice):
            return Advice(phase=meta.phase, suggestion=choice.choice, provider_used=True)
    except Exception as exc:
        # No response body, source content, user ID or private traces in logs.
        logger.info("JD metadata advice fell back locally: %s", type(exc).__name__)
    return Advice(phase=meta.phase, suggestion=_local(meta), provider_used=False)
