"""按当前服务的输出上限为文本对话分配输入预算，不依赖特定分词器。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage

from app.core.config import settings
from app.core.context_usage import ReplyContextUsage
from app.core.llm_factory import ModelRole, _ROLE_MAX_TOKENS, message_text
from app.core.llm_settings import active_provider, load_llm_settings
from app.core.tutor_options import Effort, visible_invocation, visible_output_budget

MESSAGE_OVERHEAD = 8


@dataclass(frozen=True)
class ContextLimits:
    project_window: int
    input_limit: int
    output_reserved: int
    template_reserve: int
    model_id: str
    effort: Effort | None


class BoundedPrompt(list[BaseMessage]):
    """A normal list on the wire, with local allocation counters for this prompt."""

    def __init__(self, messages, limits: ContextLimits, *, instructions, background, history, current_turn):
        super().__init__(messages)
        self.limits = limits
        self.sections = dict(instructions=instructions, background=background,
                             history=history, current_turn=current_turn)


def context_limits(role: ModelRole = "tutor", *, visible: bool = False) -> ContextLimits:
    """max_tokens 限制输出。另留约 10% 给模板、工具声明和分词估算误差。"""
    override = visible_invocation(role) if visible else None
    provider = override.provider if override else active_provider(load_llm_settings())
    configured = provider.max_tokens if provider.max_tokens is not None else visible_output_budget(None, None)
    cap = _ROLE_MAX_TOKENS[role]
    output = min(configured, cap) if cap is not None else configured
    window = settings.CHAT_CONTEXT_WINDOW_TOKENS
    if override:
        window = override.context_window or window
        if override.effort in {"low", "high", "max"}:
            output = visible_output_budget(provider.max_tokens, override.effort)
    reserve = window // 10
    budget = window - output - reserve
    if budget < 128:
        raise ValueError("模型上下文窗口不足，请调低输出上限或调整 CHAT_CONTEXT_WINDOW_TOKENS")
    return ContextLimits(window, budget, output, reserve, provider.active_model, override.effort if override else None)


def input_budget(role: ModelRole = "tutor", *, visible: bool = False) -> int:
    return context_limits(role, visible=visible).input_limit


def measured_context(
    inputs: list[BaseMessage], role: Literal["tutor", "aggregator"], *, model=None,
) -> ReplyContextUsage | None:
    if not isinstance(inputs, BoundedPrompt):
        return None
    window = inputs.limits
    # Report the allocation that produced this exact model request, not a new
    # budget reloaded from settings while the answer was streaming.
    used = sum(inputs.sections.values())
    identifiers = (getattr(model, "model_name", None), getattr(model, "model", None), window.model_id)
    model_id = next((name for name in identifiers if isinstance(name, str) and name), "")
    if not model_id or len(model_id) > 200 or used > window.input_limit:
        return None
    return ReplyContextUsage(
        role=role, model_id=model_id, effort=window.effort, project_window=window.project_window,
        input_limit=window.input_limit, input_used=used, output_reserved=window.output_reserved,
        template_reserve=window.template_reserve, **inputs.sections,
    )


def estimate_tokens(text: str) -> int:
    """粗估文本开销，平均按每个中文字符 1.5、每个 ASCII 字符 0.5 token 计算。"""
    return (len(text.encode("utf-8")) + 1) // 2


def clip_text(text: str, limit: int) -> str:
    """超长文本保留开头与结尾，避免丢失末尾的提问和约束。"""
    if limit <= 0:
        return ""
    raw = text.encode("utf-8")
    if len(raw) <= 2 * limit:
        return text
    marker = "\n[…]\n"
    available = 2 * limit - len(marker.encode("utf-8"))
    if available < 8:
        return raw[: 2 * limit].decode("utf-8", errors="ignore")
    middle = available // 2
    return (
        raw[:middle].decode("utf-8", errors="ignore")
        + marker
        + raw[-(available - middle):].decode("utf-8", errors="ignore")
    )


def message_cost(msg: BaseMessage) -> int:
    return MESSAGE_OVERHEAD + estimate_tokens(message_text(msg))


def fit_turn(turn: list[BaseMessage], budget: int) -> list[BaseMessage]:
    """整轮放入。容量不足时先满足较短的发言，把余量留给更长的发言。"""
    costs = [message_cost(msg) for msg in turn]
    if sum(costs) <= budget:
        return turn
    if budget < len(turn) * (MESSAGE_OVERHEAD + 16):
        return []
    result = turn.copy()
    for used, index in enumerate(sorted(range(len(turn)), key=costs.__getitem__)):
        allocation = budget // (len(turn) - used)
        if costs[index] > allocation:
            text = clip_text(message_text(turn[index]), allocation - MESSAGE_OVERHEAD)
            result[index] = turn[index].model_copy(update={"content": text})
        budget -= message_cost(result[index])
    return result


def bounded_messages(
    system_prompt: str,
    messages: list[BaseMessage],
    *,
    budget: int,
    background: tuple[str, ...] = (),
    limits: ContextLimits | None = None,
) -> list[BaseMessage]:
    """优先保证指令与当前问题。背景材料最多占剩余空间的一半，历史按整轮倒序选取。"""
    history = [msg for msg in messages if isinstance(msg, (HumanMessage, AIMessage))]
    question = history.pop() if history and isinstance(history[-1], HumanMessage) else None
    reserve = min(message_cost(question), budget // 2) if question else 0
    system = SystemMessage(content=clip_text(system_prompt, budget - reserve - MESSAGE_OVERHEAD))
    remaining = budget - message_cost(system)
    latest = fit_turn([question], remaining) if question else []
    remaining -= sum(map(message_cost, latest))

    prefix = [system]
    for text in background:
        allowance = min(remaining // 2, budget // 5) - MESSAGE_OVERHEAD
        if not text or allowance < 40:
            continue
        extra = SystemMessage(content=clip_text(text, allowance))
        prefix.append(extra)
        remaining -= message_cost(extra)

    recent = []
    end = len(history)
    for index in range(len(history) - 1, -1, -1):
        if not isinstance(history[index], HumanMessage):
            continue
        turn = history[index:end]
        cost = sum(map(message_cost, turn))
        if cost > remaining:
            # 若最近一轮本身就超限，至少保留问题与回答的片段。
            if not recent:
                recent.append(fit_turn(turn, remaining))
            break
        recent.append(turn)
        remaining -= cost
        end = index
    retained = [msg for turn in reversed(recent) for msg in turn]
    result = prefix + retained + latest
    if limits is None:
        return result
    return BoundedPrompt(result, limits,
                         instructions=message_cost(prefix[0]), background=sum(map(message_cost, prefix[1:])),
                         history=sum(map(message_cost, retained)), current_turn=sum(map(message_cost, latest)))
