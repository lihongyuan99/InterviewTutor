from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from typing import Optional, Any
from datetime import datetime
import asyncio
import json
import logging
import os
import re
import time
from langchain_core.messages import HumanMessage, AIMessage

from app.core.agent_builder import build_agent
from app.api.speech import speech_id
from app.core import memory, memory_settings, session_forks
from app.core.config import settings
from app.core.tools import is_public_search_request
from app.core.context_usage import ReplyContextUsage, usage_from_reply
from app.core.search_provenance import PublicSearchReport, read_search_report
from app.core.tutor_options import TutorCatalog, TutorOptions, tutor_catalog, tutor_invocation, validate_tutor_options
from app.core.visible_reply import LeadingReasoningFilter, text_delta as visible_text_delta, visible_reply
from app.core.reply_metrics import (
    FirstVisible,
    ReplyMetrics,
    ReplyMetricsCallback,
    activate_reply_metrics_callback,
    reset_reply_metrics_callback,
)
from app.core.task_plan import PLAN_SESSION_KEY
from app.core.summary.generator import summary_generator

router = APIRouter()
logger = logging.getLogger(__name__)

ENABLE_STREAMING = os.getenv("ENABLE_STREAMING", "true").lower() in {"1", "true", "yes", "on"}
ENABLE_PLAN_PROPOSAL = os.getenv("ENABLE_PLAN_PROPOSAL", "true").lower() in {"1", "true", "yes", "on"}

# Initialize the agent graph once when the module loads
agent_graph = build_agent()

# 中断状态管理：session_id -> bool (是否被中断)
_generation_interrupts: dict[str, bool] = {}
_background_tasks: set[asyncio.Task] = set()


async def _run_reply_maintenance(*, session_id: str) -> None:
    """Run housekeeping without charging it to visible-reply metrics."""

    metrics_token = activate_reply_metrics_callback(None)
    try:
        await asyncio.to_thread(
            memory.run_session_maintenance,
            session_id,
            user_id="local_user",
        )
    except Exception:
        # 回复已保存，后台维护失败不应使客户端重发整轮对话。
        logger.exception("会话维护失败 session_id=%s", session_id)
    finally:
        reset_reply_metrics_callback(metrics_token)


async def _dispatch_reply_maintenance(*, session_id: str) -> None:
    if not settings.CHAT_BACKGROUND_MAINTENANCE:
        await _run_reply_maintenance(session_id=session_id)
        return

    task = asyncio.create_task(_run_reply_maintenance(session_id=session_id))
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


class ChatRequest(BaseModel):
    task_id: Optional[str] = None
    session_id: Optional[str] = None
    message: str
    topic: Optional[str] = "General Knowledge"
    plan_hint: Optional[bool] = None
    summarize_session: bool = False
    tutor_options: Optional[TutorOptions] = None

    @property
    def explicit_summary(self) -> bool:
        # 兼容只发送按钮文字的旧版客户端。
        return self.summarize_session or self.message.strip() == "生成学习总结"


def _observed_web_search(state: Any) -> PublicSearchReport | None:
    return read_search_report(state.get("_web_search_report")) if isinstance(state, dict) else None


def _observed_context_usage(state: Any) -> ReplyContextUsage | None:
    messages = state.get("messages") if isinstance(state, dict) else None
    if messages and isinstance(messages[-1], AIMessage):
        return usage_from_reply(messages[-1])
    return None


class ChatResponse(BaseModel):
    task_id: str
    session_id: str
    reply: str
    speech_id: Optional[str] = None
    is_concluded: bool
    plan_proposal: Optional[dict] = None
    plan_status: Optional[str] = None
    suggested_replies: Optional[list[str]] = None
    metrics: ReplyMetrics
    web_search: PublicSearchReport | None = None
    context_usage: ReplyContextUsage | None = None


class StreamEvent(BaseModel):
    event: str
    data: dict


class InterruptRequest(BaseModel):
    session_id: str


def _normalize_task_id(task_id: Optional[str], session_id: Optional[str]) -> str:
    if task_id and task_id.strip():
        return task_id.strip()
    if session_id and session_id.strip():
        token = session_id.strip().split("__")[0]
        return token if token else "task_default"
    return "task_default"


def _build_session_id(
    task_id: str,
    session_id: Optional[str],
    *,
    keep_session: bool = False,
) -> tuple[str, bool]:
    """
    构建或校验 session_id。

    Returns:
        tuple: (session_id, is_new_session)
            - session_id: 返回会话 ID（可能是新生成的）
            - is_new_session: 是否创建了新会话（用于触发缓存失效）
    """
    for identifier in (task_id, (session_id or "").strip()):
        if identifier in {".", ".."} or re.search(r"[/\\\x00-\x1f]", identifier):
            raise HTTPException(status_code=400, detail="任务或会话标识无效")

    now = datetime.now()
    today_date = now.strftime("%Y%m%d")

    if session_id and session_id.strip():
        existing_session = session_id.strip()
        if session_forks.is_branch(existing_session):
            raise HTTPException(409, "请使用分支对话入口。普通导师不会载入或改写分支。")
        # 先验证归属，再决定跨日是否换会话。总结始终针对屏幕上的原会话。
        parts = existing_session.split("__")
        if len(parts) >= 2:
            if parts[0] != task_id:
                raise HTTPException(status_code=409, detail="会话不属于当前任务，请重新加载")
            session_date = parts[1]
            if not keep_session and re.fullmatch(r"\d{8}", session_date) and session_date != today_date:
                new_time = now.strftime("%H%M%S")
                return f"{task_id}__{today_date}__{new_time}", True
        # 日期一致或格式不标准，复用原 session
        return existing_session, False

    # 无 session_id，创建新的
    new_time = now.strftime("%H%M%S")
    return f"{task_id}__{today_date}__{new_time}", True


def _collect_recent_user_text(messages, limit: int = 6) -> str:
    chunks = []
    for msg in reversed(messages or []):
        if isinstance(msg, HumanMessage):
            content = msg.content or ""
            if content:
                chunks.append(content.strip())
            if len(chunks) >= limit:
                break
    return " ".join(reversed(chunks)).strip()


async def _build_plan_proposal(
    task_id: str,
    state: dict,
    fallback_text: str = "",
    plan_hint: Optional[bool] = None,
    reply_text: str = "",
) -> Optional[dict]:
    # 自动草案已移除，计划草案仅由 plan_node 产出
    return None


def _prepare_chat(request: ChatRequest):
    if not request.message.strip():
        raise HTTPException(status_code=400, detail="Message cannot be empty")
    task_id = _normalize_task_id(request.task_id, request.session_id)
    session_id, _ = _build_session_id(
        task_id, request.session_id, keep_session=request.explicit_summary
    )
    return _build_state(request, task_id, session_id)


def _build_state(request: ChatRequest, task_id: str, session_id: str):
    current_state = memory.load_session(session_id)
    _defaults = {
        "messages": [],
        "task_id": task_id,
        "current_topic": request.topic,
        "session_id": session_id,
        "user_id": "local_user",
        "conversation_summary": "",
        "summarized_msg_count": 0,
        "plan": None,
        "should_exit": False,
        "tutor_output": None,
        "judge_output": None,
        "inquiry_output": None,
        "summary_output": None,
        "last_intent": None,
        "plan_handled": None,
        "_route_source": None,
        "_requires_search": False,
    }

    if not current_state:
        current_state = _defaults
    else:
        if (
            current_state.get("task_id") not in (None, "", task_id)
            or current_state.get("session_id") not in (None, "", session_id)
        ):
            raise HTTPException(status_code=409, detail="会话不属于当前任务，请重新加载")
        for key, default_val in _defaults.items():
            current_state.setdefault(key, default_val)
        current_state["task_id"] = task_id
        current_state["session_id"] = session_id
        current_state["plan_handled"] = None
        current_state.setdefault("user_id", "local_user")
        if request.topic:
            current_state["current_topic"] = request.topic

    # Never inherit factual tool outcomes from a previous turn.
    current_state.pop("_web_search_report", None)
    current_state["_explicit_summary"] = request.explicit_summary
    current_state["_allow_memory"] = memory_settings.is_memory_enabled()
    current_state["messages"].append(HumanMessage(content=request.message))
    return current_state


def _record_model_metrics(event: dict, metrics_callback: ReplyMetricsCallback) -> None:
    """Collect model usage from LangGraph events when nested callbacks are dropped."""
    if event.get("event") not in {"on_chat_model_end", "on_llm_end"}:
        return
    metrics_callback.record_llm_end(
        event.get("data") or {},
        run_id=event.get("run_id"),
    )


async def _invoke_agent(current_state, metrics_callback: ReplyMetricsCallback):
    metrics_token = activate_reply_metrics_callback(metrics_callback)
    try:
        final_state = await agent_graph.ainvoke(
            current_state,
            config={"callbacks": [metrics_callback]},
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Agent execution failed: {str(e)}")
    finally:
        reset_reply_metrics_callback(metrics_token)

    messages = final_state.get("messages", [])
    if not messages:
        raise HTTPException(status_code=500, detail="Agent returned no messages")

    last_msg = messages[-1]
    reply_content = last_msg.content if hasattr(last_msg, "content") else str(last_msg)
    is_concluded = final_state.get("should_exit", False)

    return final_state, reply_content, is_concluded


def _split_for_stream(text: str):
    parts = [s for s in re.split(r"(?<=[。！？!?\n])", text) if s]
    if not parts:
        return [text]
    return parts


def _is_greeting(text: str) -> bool:
    if not text:
        return True
    trimmed = text.strip()
    greetings = {"\u4f60\u597d", "\u54c8\u55bd", "\u55e8", "\u5728\u5417", "\u65e9\u4e0a\u597d", "\u4e0b\u5348\u597d", "\u665a\u4e0a\u597d"}
    return trimmed in greetings


_PLAN_OFFER_PATTERNS = (
    re.compile(
        r"(?:我)?(?:想|要|希望|打算|准备)"
        r"(?:系统(?:地)?|深入(?:地)?|从零(?:开始)?|认真)?"
        r"(?:学习(?!率)|学(?!习率)|掌握|入门|复习)"
    ),
    re.compile(r"(?:系统|深入|从零(?:开始)?)(?:学习(?!率)|学(?!习率)|掌握|入门)"),
    re.compile(r"(?:准备|备战).{0,6}(?:面试|考试|考证|考研)|备考"),
    re.compile(
        r"(?:制定|生成|安排|调整|修改|更新|规划).{0,12}(?:学习|复习|备考).{0,4}计划"
        r"|(?:学习|复习|备考).{0,4}计划"
        r"|(?:计划|规划).{0,4}(?:学习|复习|备考)"
    ),
)


def _has_plan_offer_signal(text: str) -> bool:
    normalized = " ".join((text or "").strip().split())
    return bool(normalized) and any(pattern.search(normalized) for pattern in _PLAN_OFFER_PATTERNS)


def _should_offer_plan(text: str, is_new_session: bool, has_plan: bool, offer_shown: bool = False) -> bool:
    """仅对明确的持续学习目标提供计划建议。"""
    if not is_new_session or has_plan or offer_shown or is_public_search_request(text):
        return False
    if _is_greeting(text):
        return False
    return _has_plan_offer_signal(text)


def _extract_reply_from_state(final_state: dict) -> str:
    messages = final_state.get("messages", []) if isinstance(final_state, dict) else []
    if not messages:
        return ""
    last_msg = messages[-1]
    if isinstance(last_msg, dict):
        content = last_msg.get("content", "")
        if isinstance(content, list):
            return "".join(str(i.get("text", "")) for i in content if isinstance(i, dict))
        return str(content)
    return str(getattr(last_msg, "content", ""))


def _event_line(event: str, data: dict) -> str:
    return json.dumps(StreamEvent(event=event, data=data).model_dump(), ensure_ascii=False) + "\n"


async def _finish_reply(
    current_state: dict,
    final_state: dict,
    is_concluded: bool,
    metrics: ReplyMetrics,
) -> None:
    """两种传输方式共用同一套离场笔记、性能记录和后台维护逻辑。"""
    session_id = current_state["session_id"]
    if (
        is_concluded
        and current_state["_allow_memory"]
        and memory_settings.is_memory_enabled()
        and not memory.is_session_summarizing(session_id)
    ):
        # 离场时 aggregator 的最终回复就是学习笔记，复用正文避免重复调用模型。
        summary = (
            final_state.get("summary_output")
            or final_state.get("summary_out")
            or _extract_reply_from_state(final_state)
        )
        memory.set_session_summarizing(session_id, True)
        task = asyncio.create_task(_call_summary_agent(session_id, current_state["task_id"], summary))
        _background_tasks.add(task)
        task.add_done_callback(_background_tasks.discard)

    try:
        await asyncio.to_thread(memory.attach_reply_metrics, session_id, metrics.model_dump())
    except Exception:
        logger.exception("保存回复指标失败 session_id=%s", session_id)
    await _dispatch_reply_maintenance(session_id=session_id)


@router.get("/chat/options", response_model=TutorCatalog)
async def chat_options():
    return await tutor_catalog()


async def _tutor_selection(request: ChatRequest):
    try:
        return await validate_tutor_options(None if request.explicit_summary else request.tutor_options)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/chat", response_model=ChatResponse)
async def chat_endpoint(request: ChatRequest):
    """
    核心对话接口。
    接收用户的输入，加载历史会话状态，调用 Agent，并返回 AI 的回复。
    """
    started_at = time.perf_counter()
    metrics_callback = ReplyMetricsCallback()
    current_state = await asyncio.to_thread(_prepare_chat, request)
    task_id = current_state["task_id"]
    session_id = current_state["session_id"]

    # 调用主 Agent
    selection = await _tutor_selection(request)
    token = tutor_invocation.set(selection)
    try:
        final_state, reply_content, is_concluded = await _invoke_agent(current_state, metrics_callback)
    finally:
        tutor_invocation.reset(token)
    saved_reply_id = speech_id(reply_content) if reply_content else None

    # 检查是否是新会话（用于判断是否提供计划建议）
    is_first_message = len(current_state.get("messages", [])) <= 1
    plan_data = memory.get_task_plan_data(task_id)
    plan_session = plan_data.get(PLAN_SESSION_KEY) if isinstance(plan_data, dict) else None
    plan_status = plan_session.get("status") if isinstance(plan_session, dict) else None
    offer_shown = plan_status in {
        "offer_shown",
        "await_offer",
        "await_confirm",
        "await_plan_confirm",
        "await_exit_confirm",
        "collecting",
        "paused",
    }
    if _should_offer_plan(request.message, is_first_message, memory.has_task_plan(task_id), offer_shown):
        reply_content = (
            reply_content.rstrip()
            + '\n\n如果你需要我帮你制定学习计划，直接回复“需要”即可。'
        )
        try:
            memory.save_task_plan(
                task_id=task_id,
                plan={PLAN_SESSION_KEY: {"status": "await_offer"}},
            )
        except Exception:
            pass

    plan_proposal = final_state.get("plan_proposal") if isinstance(final_state, dict) else None
    suggested_replies = final_state.get("suggested_replies") if isinstance(final_state, dict) else None
    plan_data = memory.get_task_plan_data(task_id)
    plan_session = plan_data.get(PLAN_SESSION_KEY) if isinstance(plan_data, dict) else None
    plan_status = plan_session.get("status") if isinstance(plan_session, dict) else None
    metrics = metrics_callback.snapshot(started_at)
    await _finish_reply(current_state, final_state, is_concluded, metrics)
    logger.info(
        "[性能] endpoint=chat route_source=%s total_ms=%d llm_calls=%d",
        final_state.get("_route_source", "unknown") if isinstance(final_state, dict) else "unknown",
        metrics.elapsed_ms,
        metrics.llm_calls,
    )

    return ChatResponse(
        task_id=task_id,
        session_id=session_id,
        reply=reply_content,
        speech_id=saved_reply_id,
        is_concluded=is_concluded,
        plan_proposal=plan_proposal,
        plan_status=plan_status,
        suggested_replies=suggested_replies,
        metrics=metrics,
        web_search=_observed_web_search(final_state),
        context_usage=_observed_context_usage(final_state),
    )


@router.post("/chat/stream")
async def chat_stream_endpoint(request: ChatRequest):
    # 在发送 start 之前完成归属检查，冲突直接返回 HTTP 409。
    started_at = time.perf_counter()
    current_state = await asyncio.to_thread(_prepare_chat, request)
    selection = await _tutor_selection(request)
    task_id = current_state["task_id"]
    session_id = current_state["session_id"]

    # 清除旧的中断状态（如果有）
    _clear_interrupt(session_id)

    async def _gen():
        first_visible = FirstVisible()
        filters: dict[str, LeadingReasoningFilter] = {}
        metrics_callback = ReplyMetricsCallback()
        metrics_token = None
        options_token = tutor_invocation.set(selection)
        try:
            yield _event_line("start", {"task_id": task_id, "session_id": session_id})

            # 发送意图识别开始事件
            yield _event_line("intent", {"status": "analyzing", "text": "get!面试教练正在思考中..."})

            final_state = None
            streamed_any = False
            should_exit = False
            saved_modules = None  # 保存 modules 信息，用于 node 事件
            saved_route_source = "unknown"
            web_search_report = None

            # 优先使用 LangGraph 事件流（真流式），若上游不支持则自动回退到后处理分片
            metrics_token = activate_reply_metrics_callback(metrics_callback)
            async for event in agent_graph.astream_events(
                current_state,
                config={"callbacks": [metrics_callback]},
                version="v1",
            ):
                # 检查中断请求
                if _check_interrupt(session_id):
                    print(f"⚠️ 生成被用户中断：{session_id}")
                    _clear_interrupt(session_id)
                    yield _event_line("interrupted", {"reason": "user_requested"})
                    return

                event_name = event.get("event", "")
                metadata = event.get("metadata", {}) or {}
                node_name = metadata.get("langgraph_node")
                _record_model_metrics(event, metrics_callback)

                # 监听意图识别节点（analyzer）完成，保存 modules 信息
                if node_name == "analyzer" and event_name == "on_chain_end":
                    # 意图识别完成，解析结果
                    output = (event.get("data") or {}).get("output")
                    if isinstance(output, dict) and output.get("plan"):
                        saved_route_source = str(output.get("_route_source") or "unknown")
                        plan = output["plan"]
                        # 处理 Pydantic 模型对象
                        is_pydantic = hasattr(plan, "model_dump")
                        plan_dict = plan.model_dump() if is_pydantic else plan
                        # 最终节点只返回本节点更新，通常不含 analyzer 的 should_exit。
                        should_exit = bool(output.get("should_exit", plan_dict.get("is_concluding")))

                        # 构建激活的模块列表
                        modules = []
                        if plan_dict.get("needs_tutor_answer"):
                            modules.append("tutor_answer")
                        if plan_dict.get("needs_judge"):
                            modules.append("judge")
                        if plan_dict.get("needs_inquiry"):
                            modules.append("inquiry")
                        if plan_dict.get("request_summary"):
                            modules.append("summary")
                        if plan_dict.get("request_plan"):
                            modules.append("plan")
                        if plan_dict.get("is_concluding"):
                            modules.append("concluding")

                        # 保存 modules 信息
                        saved_modules = modules

                        # 发送意图识别结果（只显示模块，不显示思考过程）
                        modules_str = " + ".join(modules) if modules else "闲聊"
                        yield _event_line("intent", {
                            "status": "analyzed",
                            "text": modules_str,
                            "modules": modules
                        })

                # 最终回复节点开始，发送 node 事件（使用保存的 modules 信息）
                if node_name in {"aggregator", "direct_tutor", "web_search_tutor"} and event_name == "on_chain_start" and saved_modules:
                    if saved_modules:
                        yield _event_line("node", {
                            "status": "processing",
                            "node_name": saved_modules[0],
                            "modules": saved_modules
                        })

                # 流式输出 token
                if event_name == "on_chat_model_stream" and node_name in {"aggregator", "direct_tutor"}:
                    chunk = (event.get("data") or {}).get("chunk")
                    key = str(event.get("run_id") or node_name)
                    if key not in filters:
                        filters[key] = LeadingReasoningFilter()
                    text_delta = filters[key].feed(visible_text_delta(chunk))
                    if text_delta:
                        streamed_any = True
                        first_visible.observe(text_delta, "model_stream")
                        yield _event_line("delta", {"text": text_delta})

                # Web evidence answers are buffered so only the final, backend-built citations are sent.
                if event_name == "on_chain_end" and node_name in {"aggregator", "direct_tutor", "web_search_tutor", "plan"}:
                    output = (event.get("data") or {}).get("output")
                    if isinstance(output, dict):
                        final_state = output
                        if node_name == "web_search_tutor":
                            observed = _observed_web_search(output)
                            if observed and observed != web_search_report:
                                web_search_report = observed
                                yield _event_line("action", {
                                    "action": "web_search", "report": observed.model_dump(),
                                })

            reset_reply_metrics_callback(metrics_token)
            metrics_token = None

            # 检查中断（在 agent 执行完成后）
            if _check_interrupt(session_id):
                print(f"⚠️ 生成被用户中断：{session_id}")
                _clear_interrupt(session_id)
                yield _event_line("interrupted", {"reason": "user_requested"})
                return

            # 某些运行时不会给到完整 output，这里兜底从持久化会话读取最终状态
            if not isinstance(final_state, dict):
                final_state = await asyncio.to_thread(memory.load_session, session_id) or {}

            reply_content = visible_reply(_extract_reply_from_state(final_state))
            saved_reply_id = speech_id(reply_content) if reply_content else None
            offer_text = ""
            # 检查是否是新会话（用于判断是否提供计划建议）
            is_first_message = len(current_state.get("messages", [])) <= 1
            plan_data = memory.get_task_plan_data(task_id)
            plan_session = plan_data.get(PLAN_SESSION_KEY) if isinstance(plan_data, dict) else None
            plan_status = plan_session.get("status") if isinstance(plan_session, dict) else None
            offer_shown = plan_status in {
                "offer_shown",
                "await_offer",
                "await_confirm",
                "await_plan_confirm",
                "await_exit_confirm",
                "collecting",
                "paused",
            }
            if _should_offer_plan(request.message, is_first_message, memory.has_task_plan(task_id), offer_shown):
                offer_text = '\n\n如果你需要我帮你制定学习计划，直接回复“需要”即可。'
                reply_content = reply_content.rstrip() + offer_text
                try:
                    memory.save_task_plan(
                        task_id=task_id,
                        plan={PLAN_SESSION_KEY: {"status": "await_offer"}},
                    )
                except Exception:
                    pass

            # 事件流未产出 token 时，回退到句子分片流
            if not streamed_any and reply_content:
                if ENABLE_STREAMING:
                    for chunk in _split_for_stream(reply_content):
                        # 检查中断请求
                        if _check_interrupt(session_id):
                            print(f"⚠️ 生成被用户中断：{session_id}")
                            _clear_interrupt(session_id)
                            yield _event_line("interrupted", {"reason": "user_requested"})
                            return
                        first_visible.observe(chunk, "buffered")
                        yield _event_line("delta", {"text": chunk})
                        await asyncio.sleep(0.02)
                else:
                    first_visible.observe(reply_content, "buffered")
                    yield _event_line("delta", {"text": reply_content})

            if streamed_any and offer_text:
                first_visible.observe(offer_text, "buffered")
                yield _event_line("delta", {"text": offer_text})

            is_concluded = bool(final_state.get("should_exit", should_exit))

            plan_proposal = final_state.get("plan_proposal") if isinstance(final_state, dict) else None
            suggested_replies = final_state.get("suggested_replies") if isinstance(final_state, dict) else None
            plan_data = memory.get_task_plan_data(task_id)
            plan_session = plan_data.get(PLAN_SESSION_KEY) if isinstance(plan_data, dict) else None
            plan_status = plan_session.get("status") if isinstance(plan_session, dict) else None
            metrics = metrics_callback.snapshot(started_at, first_visible)
            await _finish_reply(current_state, final_state, is_concluded, metrics)
            logger.info(
                "[性能] endpoint=chat_stream route_source=%s first_visible_ms=%s total_ms=%d llm_calls=%d",
                saved_route_source,
                metrics.first_visible_ms,
                metrics.elapsed_ms,
                metrics.llm_calls,
            )

            context_usage = _observed_context_usage(final_state)
            yield _event_line("done", {
                "task_id": task_id,
                "session_id": session_id,
                "speech_id": saved_reply_id,
                "is_concluded": is_concluded,
                "plan_proposal": plan_proposal,
                "plan_status": plan_status,
                "suggested_replies": suggested_replies,
                "metrics": metrics.model_dump(),
                "web_search": web_search_report.model_dump() if web_search_report else None,
                "context_usage": context_usage.model_dump() if context_usage else None,
            })
        except HTTPException as e:
            yield _event_line("error", {"message": str(e.detail), "status": e.status_code})
        except Exception as e:
            yield _event_line("error", {"message": str(e), "status": 500})
        finally:
            if metrics_token is not None:
                reset_reply_metrics_callback(metrics_token)
            tutor_invocation.reset(options_token)

    return StreamingResponse(_gen(), media_type="application/x-ndjson")


async def _call_summary_agent(session_id: str, task_id: str, summary_text: str = None):
    """
    保存会话总结到笔记文件（异步后台任务）

    Args:
        session_id: 会话 ID
        task_id: 任务 ID
        summary_text: 可选的已生成总结文本，如果为 None 则重新生成
    """
    try:
        if not memory_settings.is_memory_enabled():
            return
        # 从 memory 加载会话消息
        session_data = await asyncio.to_thread(memory.get_session_messages, session_id)
        if not session_data or session_data.get("task_id") != task_id:
            return

        # 如果没有传入总结文本，从会话数据生成
        if not summary_text:
            messages = session_data.get("messages", [])
            topic = session_data.get("topic", "General")

            # 生成总结
            summary_text = await asyncio.to_thread(
                summary_generator.generate_session_note,
                conversation_history=messages,
                topic=topic
            )

        # 将总结保存到笔记文件
        if summary_text and memory_settings.is_memory_enabled():
            from app.utils import file_io

            note_filename = f"{session_id}_summary.md"
            note_path = os.path.join(memory.NOTES_DIR, note_filename)

            # 添加元数据头
            header = f"""---
source_session: {session_id}
date: {datetime.now().strftime("%Y-%m-%d")}
topic: {task_id}
---

"""
            await asyncio.to_thread(file_io.save_text, header + summary_text, note_path)
            print(f"✅ 总结已保存：{note_path}")

    except Exception as e:
        print(f"⚠️ 生成总结异常：{e}")
    finally:
        memory.set_session_summarizing(session_id, False)


@router.post("/chat/interrupt")
async def interrupt_chat(request: InterruptRequest):
    """
    中断当前正在进行的生成
    """
    session_id = request.session_id
    if session_id:
        _generation_interrupts[session_id] = True
        # 清理旧的中断记录（防止内存泄漏）
        if len(_generation_interrupts) > 100:
            _generation_interrupts.clear()
    return {"status": "interrupted", "session_id": session_id}


def _check_interrupt(session_id: str) -> bool:
    """检查是否有中断请求"""
    return _generation_interrupts.get(session_id, False)


def _clear_interrupt(session_id: str):
    """清除中断状态"""
    _generation_interrupts.pop(session_id, None)
