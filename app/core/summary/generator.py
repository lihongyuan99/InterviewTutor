"""
总结生成器核心逻辑
"""
from typing import Any, Dict, Iterable, List
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from app.core.context_budget import bounded_messages, clip_text, input_budget
from app.core.llm_factory import create_chat_model, message_text
from app.core.summary.prompts import (
    SUMMARIZER_REVIEW_PROMPT,
    SUMMARIZER_NOTE_PROMPT,
    DAILY_SUMMARY_PROMPT,
    TASK_SUMMARY_PROMPT,
    TASK_TITLE_PROMPT
)


TASK_TITLES = {
    "task_1": "掌握随机森林算法",
    "task_2": "雅思口语备考",
    "task_3": "React Hooks 深入",
    "task_4": "机器学习数学基础",
}


class SummaryGenerator:
    """总结生成器"""

    def __init__(self):
        """总结模型在调用时创建，以便即时应用用户的新配置。"""

    def _model(self, *, maintenance: bool = False):
        return create_chat_model(role="maintenance" if maintenance else "summary")

    def _summarize(self, prompt: str, history: Iterable[dict], instruction: str) -> str:
        """保留师生身份，长对话按整轮选取，预留最后的总结指令。"""
        roles = {"user": HumanMessage, "assistant": AIMessage}
        messages = [
            roles[msg["role"]](content=message_text(msg.get("content", "")))
            for msg in history if msg.get("role") in roles
        ]
        messages.append(HumanMessage(content=instruction))
        inputs = bounded_messages(prompt, messages, budget=input_budget("summary"))
        return message_text(self._model().invoke(inputs))

    def generate_review_summary(
        self,
        conversation_history: List[Dict[str, str]],
        topic: str = "General"
    ) -> str:
        """生成临时回顾总结。"""
        return self._summarize(
            SUMMARIZER_REVIEW_PROMPT + "\n当前话题：" + clip_text(topic or "", 128),
            conversation_history,
            "请总结我们刚才对话的核心要点。",
        )

    def generate_session_note(
        self,
        conversation_history: List[Dict[str, str]],
        topic: str = "General"
    ) -> str:
        """生成离场学习笔记。"""
        return self._summarize(
            SUMMARIZER_NOTE_PROMPT + "\n当前话题：" + clip_text(topic or "", 128),
            conversation_history,
            "请生成一份高密度的学习简报。",
        )

    @staticmethod
    def _session_history(sessions: List[Dict[str, Any]]):
        # list_task_sessions 按最近更新时间倒序返回，先恢复时间顺序。
        for session in reversed(sessions):
            yield from session.get("messages", [])

    def generate_daily_summary(
        self,
        sessions: List[Dict[str, Any]],
        task_id: str,
        date: str
    ) -> str:
        """生成每日学习总结。"""
        return self._summarize(
            DAILY_SUMMARY_PROMPT.format(date=date, task_title=TASK_TITLES.get(task_id, task_id)),
            self._session_history(sessions),
            "请生成今日学习报告。",
        )

    def generate_task_summary(
        self,
        sessions: List[Dict[str, Any]],
        task_id: str
    ) -> str:
        """生成任务学习总结。"""
        return self._summarize(
            TASK_SUMMARY_PROMPT.format(task_title=TASK_TITLES.get(task_id, task_id)),
            self._session_history(sessions),
            "请生成任务学习总结。",
        )

    def generate_task_title(self, conversation_history: List[Dict[str, str]]) -> str:
        """根据对话内容自动生成任务标题（2-8 字）。

        只取用户发言作为依据（最能反映学习意图），做长度兜底清理。
        失败时返回空字符串，由调用方决定是否保留原标题。
        """
        # 仅拼接用户消息，避免助手冗长回复稀释主题信号
        user_texts = [
            str(msg.get("content", "")).strip()
            for msg in conversation_history
            if msg.get("role") == "user" and str(msg.get("content", "")).strip()
        ]
        conversation_text = "\n".join(user_texts)
        if not conversation_text:
            return ""

        prompt_text = TASK_TITLE_PROMPT.format(conversation_text=conversation_text[:2000])
        try:
            response = self._model(maintenance=True).invoke(
                [SystemMessage(content="你是简洁的中文标题生成器。"),
                 HumanMessage(content=prompt_text)]
            )
        except Exception:
            return ""

        title = message_text(response).strip()
        # 清理可能被模型带上的引号、标点与换行
        title = title.strip(" \t\r\n\"'“”‘’《》【】#*·-—")
        # 兜底：过短（如纯标点被清空）或过长则放弃
        if not title or len(title) > 16:
            return ""
        return title


# 全局单例
summary_generator = SummaryGenerator()
