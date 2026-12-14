from __future__ import annotations

import os
import datetime
import hashlib
import json
import logging
from typing import Dict, Any, List, Optional
from langchain_core.messages import messages_to_dict, messages_from_dict, BaseMessage
from langchain_core.messages import HumanMessage, AIMessage

from app.core.models import AgentState
from app.core.memory_settings import is_memory_enabled
from app.core.context_usage import usage_from_reply
from app.core.reply_metrics import ReplyMetrics
from app.core.search_provenance import SAVED_SEARCH_PROVENANCE, read_search_report
from app.utils import file_io

logger = logging.getLogger(__name__)

# Paths Configuration
MEMORY_DIR = "memory/sessions"
NOTES_DIR = "memory/notes"
TASK_INDEX_DIR = "memory/task_index"
TASK_INDEX_PATH = os.path.join(TASK_INDEX_DIR, "tasks.json")

# 防重复总结标记（内存级别）
_SUMMARIZING_SESSIONS = set()

# 任务自动命名：占位/未命名标题集合，命中则视为「尚未起名」
_PLACEHOLDER_TITLES = {"新的学习", "学习任务", "General Knowledge", ""}

# 触发自动命名的累计用户消息数阈值
AUTO_TITLE_MIN_USER_MSGS = 4

# 防重复自动命名标记（内存级别，避免同一任务并发/重复触发 LLM）
_AUTO_TITLING_TASKS = set()

# 异步调度用的锁，避免在事件循环中重复创建后台任务
import threading as _threading
_auto_title_lock = _threading.Lock()

# 会话快照、指标和后台摘要可能并发写同一个 JSON；按会话串行化写入，
# 避免共享 ``.tmp`` 文件互相覆盖。
_session_locks_guard = _threading.Lock()
_session_locks: Dict[str, _threading.RLock] = {}
_maintenance_lock = _threading.Lock()
_MAINTAINING_SESSIONS: set[str] = set()
_PENDING_MAINTENANCE: set[str] = set()
_profile_lock = _threading.RLock()
_notes_lock = _threading.RLock()
JD_PLAN_RECEIPTS_KEY = "_jd_plan_receipts_v1"


def _get_session_lock(session_id: str) -> _threading.RLock:
    with _session_locks_guard:
        return _session_locks.setdefault(session_id, _threading.RLock())


def _get_daily_note_path(task_id: str, date: str) -> str:
    return os.path.join(NOTES_DIR, "daily", task_id, f"{date}.md")


def _get_task_note_path(task_id: str) -> str:
    return os.path.join(NOTES_DIR, "task", f"{task_id}.md")

def _get_task_plan_path(task_id: str) -> str:
    return os.path.join(NOTES_DIR, "task", f"{task_id}.json")


def _load_task_index() -> List[Dict[str, Any]]:
    if not os.path.exists(TASK_INDEX_PATH):
        return []
    try:
        data = file_io.load_json(TASK_INDEX_PATH)
    except Exception:
        return []
    if not isinstance(data, list):
        return []
    return [item for item in data if isinstance(item, dict)]


def _save_task_index(items: List[Dict[str, Any]]):
    _backup_task_index()
    file_io.save_json(items, TASK_INDEX_PATH)


def _backup_task_index(max_backups: int = 10):
    """写入前备份当前 tasks.json，防止意外清空后无法恢复。

    每次写入前，将现有文件复制为带时间戳的备份，保留最近 ``max_backups`` 份。
    仅当现有文件非空时才备份（空文件无备份价值）。
    """
    import shutil
    import time

    if not os.path.exists(TASK_INDEX_PATH):
        return
    try:
        data = file_io.load_json(TASK_INDEX_PATH)
    except Exception:
        return
    # 空列表无备份价值，跳过（避免备份污染）
    if not isinstance(data, list) or len(data) == 0:
        return

    backup_dir = os.path.join(TASK_INDEX_DIR, "backup")
    os.makedirs(backup_dir, exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    backup_path = os.path.join(backup_dir, f"tasks_{ts}.json")
    try:
        shutil.copy2(TASK_INDEX_PATH, backup_path)
    except Exception:
        return

    # 清理超出数量的旧备份
    backups = sorted(
        (f for f in os.listdir(backup_dir) if f.startswith("tasks_") and f.endswith(".json")),
        reverse=True,
    )
    for old in backups[max_backups:]:
        try:
            os.remove(os.path.join(backup_dir, old))
        except Exception:
            pass


def _normalize_task_item(item: Dict[str, Any]) -> Dict[str, Any]:
    """Return the public task shape without rewriting legacy task data."""
    normalized = dict(item)
    normalized.setdefault("kind", "legacy_learning")
    normalized.setdefault("target_role", None)
    normalized.setdefault("target_companies", [])
    normalized.setdefault("interview_date", None)
    normalized.setdefault("experience_level", None)
    return normalized


def list_tasks(
    status: Optional[str] = None,
    kind: Optional[str] = None,
) -> List[Dict[str, Any]]:
    tasks = [_normalize_task_item(item) for item in _load_task_index()]
    if status:
        tasks = [item for item in tasks if item.get("status") == status]
    if kind:
        tasks = [item for item in tasks if item.get("kind") == kind]
    tasks.sort(key=lambda item: item.get("updated_at", ""), reverse=True)
    return tasks


def get_task(task_id: str) -> Optional[Dict[str, Any]]:
    for item in _load_task_index():
        if item.get("id") == task_id:
            return _normalize_task_item(item)
    return None


def upsert_task(
    task_id: str,
    title: str,
    icon: str,
    status: str = "active",
    *,
    kind: Optional[str] = None,
    target_role: Optional[str] = None,
    target_companies: Optional[List[str]] = None,
    interview_date: Optional[str] = None,
    experience_level: Optional[str] = None,
    resume_id: Optional[str] = None,
) -> Dict[str, Any]:
    now = datetime.datetime.now().isoformat()
    tasks = _load_task_index()
    existing = None
    for item in tasks:
        if item.get("id") == task_id:
            existing = item
            break

    if existing is None:
        existing = {
            "id": task_id,
            "created_at": now,
        }
        tasks.insert(0, existing)

    existing.update({
        "title": title,
        "icon": icon,
        "status": status,
        "updated_at": now,
    })
    if kind is not None:
        existing["kind"] = kind
    if target_role is not None:
        existing["target_role"] = target_role
    if target_companies is not None:
        existing["target_companies"] = target_companies
    if interview_date is not None:
        existing["interview_date"] = interview_date
    if experience_level is not None:
        existing["experience_level"] = experience_level
    if resume_id is not None:
        existing["resume_id"] = resume_id
    _save_task_index(tasks)
    return _normalize_task_item(existing)


def update_task_status(task_id: str, status: str) -> Optional[Dict[str, Any]]:
    now = datetime.datetime.now().isoformat()
    tasks = _load_task_index()
    for item in tasks:
        if item.get("id") == task_id:
            item["status"] = status
            item["updated_at"] = now
            _save_task_index(tasks)
            return item
    return None


def update_task(task_id: str, title: Optional[str] = None, icon: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """更新任务的名称和/或图标"""
    now = datetime.datetime.now().isoformat()
    tasks = _load_task_index()
    for item in tasks:
        if item.get("id") == task_id:
            if title is not None:
                item["title"] = title
            if icon is not None:
                item["icon"] = icon
            item["updated_at"] = now
            _save_task_index(tasks)
            return _normalize_task_item(item)
    return None


def update_task_fields(task_id: str, updates: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Update explicitly supplied task fields, including nullable goal metadata."""
    allowed = {
        "title",
        "icon",
        "kind",
        "target_role",
        "target_companies",
        "interview_date",
        "experience_level",
        "resume_id",
    }
    payload = {key: value for key, value in updates.items() if key in allowed}
    if not payload:
        return None

    now = datetime.datetime.now().isoformat()
    tasks = _load_task_index()
    for item in tasks:
        if item.get("id") == task_id:
            item.update(payload)
            item["updated_at"] = now
            _save_task_index(tasks)
            return _normalize_task_item(item)
    return None


def delete_task(task_id: str) -> bool:
    tasks = _load_task_index()
    next_tasks = [item for item in tasks if item.get("id") != task_id]
    if len(next_tasks) == len(tasks):
        return False
    _save_task_index(next_tasks)
    return True


def _file_updated_at(path: str) -> str:
    if not os.path.exists(path):
        return ""
    ts = os.path.getmtime(path)
    return datetime.datetime.fromtimestamp(ts).isoformat()


def _date_from_session_meta(session: Dict[str, Any]) -> str:
    """
    从 session 元数据中提取日期。

    优先级：
    1. session_id 中的日期（创建日期）- 用于准确归类
    2. last_updated 中的日期（最后更新日期）- 兜底
    """
    # 优先从 session_id 提取日期（创建日期）
    session_id = session.get("session_id", "")
    parts = session_id.split("__")
    if len(parts) >= 2 and len(parts[1]) == 8 and parts[1].isdigit():
        raw = parts[1]
        return f"{raw[0:4]}-{raw[4:6]}-{raw[6:8]}"

    # 兜底：使用 last_updated
    last_updated = session.get("last_updated", "")
    if isinstance(last_updated, str) and len(last_updated) >= 10 and "-" in last_updated:
        return last_updated[:10]

    return datetime.datetime.now().strftime("%Y-%m-%d")


def _display_date(date_str: str) -> str:
    try:
        dt = datetime.datetime.strptime(date_str, "%Y-%m-%d")
        return f"{dt.month}月{dt.day}日"
    except Exception:
        return date_str


def _read_daily_note_sections(task_id: str, date: str) -> Dict[str, List[str]]:
    path = _get_daily_note_path(task_id, date)
    if not os.path.exists(path):
        return {"key_learnings": [], "review_areas": []}

    try:
        content = file_io.load_text(path)
    except Exception:
        return {"key_learnings": [], "review_areas": []}

    key_learnings: List[str] = []
    review_areas: List[str] = []
    section = ""
    for line in content.splitlines():
        txt = line.strip()
        if txt.startswith("##"):
            if "今日要点" in txt:
                section = "key"
            elif "待复习" in txt:
                section = "review"
            else:
                section = ""
            continue

        if txt.startswith("-"):
            item = txt[1:].strip()
            if not item:
                continue
            if section == "key":
                key_learnings.append(item)
            elif section == "review":
                review_areas.append(item)

    return {
        "key_learnings": key_learnings,
        "review_areas": review_areas,
    }

def _get_session_path(session_id: str) -> str:
    """Get the absolute path for a session JSON file."""
    if not session_id or os.path.basename(session_id) != session_id or "\\" in session_id:
        raise ValueError("Invalid session ID")
    return os.path.join(MEMORY_DIR, f"{session_id}.json")

def _get_note_path(session_id: str, topic: Optional[str] = None) -> str:
    """
    Get the absolute path for a markdown note file.
    If topic is provided, include it in the filename for better readability.
    """
    # Sanitize topic to be filename friendly if present
    filename = f"{session_id}"
    if topic:
        # Simple sanitization: replace spaces with _, remove non-alphanumeric chars
        safe_topic = "".join(c if c.isalnum() or c in ('-', '_') else '_' for c in topic)
        filename += f"_{safe_topic}"
    
    return os.path.join(NOTES_DIR, f"{filename}.md")

def save_session(state: AgentState, *, index_for_rag: bool = True) -> str:
    """
    Persist the current agent state to disk (Full Snapshot).

    1. Saves the raw session data (messages, metadata) to JSON.
    2. If a conclusion note exists (summary_output), saves it to Markdown.
    3. [RAG] Indexes conversation pairs into vector store (if enabled).

    Returns:
        The path to the saved JSON session file.
    """
    session_id = state.get("session_id")
    if not session_id:
        # If no session ID, we can't save. Ideally should generate one or error.
        # For now, let's assume session_id is always present in State as per logical flow.
        return ""

    # 1. Serialize Messages (LangChain -> List[Dict])
    # This handles HumanMessage, AIMessage, ToolMessage, etc. automatically.
    serialized_messages = messages_to_dict(state["messages"])

    # 2. Construct Session Storage Object
    session_data = {
        "session_id": session_id,
        "task_id": state.get("task_id"),
        "last_updated": datetime.datetime.now().isoformat(),
        "topic": state.get("current_topic", "General"),
        "conversation_summary": state.get("conversation_summary"), # The Compressed Context (B)
        "summarized_msg_count": state.get("summarized_msg_count", 0),
        "messages": serialized_messages # The Full Log (A)
    }

    # An in-flight reply can carry a stale snapshot. Merge append-only chat
    # history with the CURRENT summary, metrics and consent cursors under lock.
    json_path = _get_session_path(session_id)
    with _get_session_lock(session_id):
        try:
            previous = file_io.load_json(json_path)
        except FileNotFoundError:
            previous = {}
        old = previous.get("messages") or []
        count = len(serialized_messages)
        if previous.get("task_id") and previous["task_id"] != session_data["task_id"]:
            raise ValueError("会话不属于当前面试目标")
        if len(old) > count:
            raise ValueError("会话已更新，请刷新后再试")
        if old and all(
            a.get("type") == b.get("type")
            and a.get("data", {}).get("content") == b.get("data", {}).get("content")
            for a, b in zip(old, serialized_messages)
        ):
            serialized_messages[:len(old)] = old
            for key in ("conversation_summary", "summarized_msg_count", "summary_floor"):
                if key in previous:
                    session_data[key] = previous[key]

        # The cursor is both a high-water mark and a durable consent boundary.
        # Never backfill legacy turns whose consent is unknown after an upgrade.
        allowed = state.get("_allow_memory") is not False and is_memory_enabled()
        for key in ("vector_cursor", "profile_cursor"):
            session_data[key] = int(previous.get(key, len(old))) if allowed else count
        file_io.save_json(session_data, json_path)

    # 4. Save Markdown Note (if applicable)
    # Only save note if we are in a concluding state and actually have a note generated
    # 记忆总开关关闭时停写 AI 自动离场笔记（用户手动笔记不受影响）
    if (
        state.get("should_exit")
        and state.get("summary_output")
        and allowed and is_memory_enabled()
    ):
        note_content = state["summary_output"]

        # Add metadata header to the note
        header = f"""---
source_session: {session_id}
date: {datetime.datetime.now().strftime("%Y-%m-%d")}
topic: {state.get("current_topic", "General")}
---

"""
        full_note = header + note_content

        note_path = _get_note_path(session_id, state.get("current_topic"))
        file_io.save_text(full_note, note_path)

    # 5. [RAG] Index conversation into vector store (if enabled)
    if index_for_rag and allowed:
        _index_pending_turns(session_id, state.get("task_id"))

    # 6. 任务自动命名：会话累计足够用户消息且标题仍为占位时，异步生成标题回写
    maybe_auto_title_task(state.get("task_id"), serialized_messages)

    return json_path


def _message_prefix_digest(messages: List[Dict[str, Any]], end: int) -> str:
    payload = json.dumps(
        messages[:end],
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _commit_session_summary(
    session_id: str,
    *,
    expected_cursor: int,
    expected_prefix_digest: str,
    new_summary: str,
    new_cursor: int,
    expected_floor: int = 0,
) -> bool:
    """Apply a background summary without replacing newer chat messages."""

    path = _get_session_path(session_id)
    with _get_session_lock(session_id):
        try:
            current = file_io.load_json(path)
        except (FileNotFoundError, TypeError, ValueError):
            return False
        messages = current.get("messages")
        if not isinstance(messages, list) or len(messages) < new_cursor:
            return False
        if int(current.get("summarized_msg_count", 0) or 0) != expected_cursor:
            return False
        if current.get("summary_floor", 0) != expected_floor:
            return False
        if _message_prefix_digest(messages, new_cursor) != expected_prefix_digest:
            return False
        current["conversation_summary"] = new_summary
        current["summarized_msg_count"] = new_cursor
        file_io.save_json(current, path)
        return True


def _update_learning_profile_from_messages(
    messages: List[BaseMessage], *, user_id: str, task_id: str, session_id: str
) -> None:
    from app.core import learning_profile, profile_store

    cards = []
    for question, answer in zip(messages, messages[1:]):
        if isinstance(question, HumanMessage) and isinstance(answer, AIMessage):
            cards.extend(learning_profile.extract_learning_facts(
                user_text=question.content or "", assistant_text="",
                source=session_id, task_id=task_id,
            ))
    if cards and is_memory_enabled():
        profile = profile_store.load_profile(user_id)
        profile_store.save_profile(learning_profile.upsert_cards(profile, cards))


def _advance_cursor(session_id: str, key: str, end: int) -> None:
    path = _get_session_path(session_id)
    with _get_session_lock(session_id):
        current = file_io.load_json(path)
        if int(current.get(key, 0)) < end:
            current[key] = end
            file_io.save_json(current, path)


def _pending_turns(session_id: str, key: str):
    raw = file_io.load_json(_get_session_path(session_id))
    messages = raw["messages"]
    end = len(messages)
    if end and messages[-1].get("type") == "human":
        end -= 1
    # Legacy transcripts lack consent cursors. Only process turns appended
    # after save_session establishes the first explicit boundary.
    start = int(raw.get(key, end))
    return raw, start, end, messages[start:end]


def _index_pending_turns(session_id: str, task_id: Optional[str]) -> None:
    if not task_id or not is_memory_enabled():
        return
    from app.core.vector_store import task_index_lock

    # Acquire locks in the same order as clear: goal first, then session.
    # Never hold the session write lock during an embedding call.
    with task_index_lock(task_id):
        raw, start, end, messages = _pending_turns(session_id, "vector_cursor")
        if raw.get("task_id") != task_id:
            return
        if messages and _index_session_for_rag(
            session_id=session_id, task_id=task_id, messages=messages,
            topic=raw.get("topic", "General"), start_index=start,
        ):
            _advance_cursor(session_id, "vector_cursor", end)


def _maintain_once(session_id: str, user_id: str) -> bool:
    from app.core import context_rag

    raw = file_io.load_json(_get_session_path(session_id))
    serialized = raw["messages"]
    cursor = int(raw.get("summarized_msg_count") or 0)
    floor = int(raw.get("summary_floor") or 0)
    state = {
        "messages": messages_from_dict(serialized),
        "task_id": raw.get("task_id"),
        "session_id": session_id,
        "current_topic": raw.get("topic", "General"),
        "conversation_summary": raw.get("conversation_summary") or "",
        "summarized_msg_count": max(cursor, floor),
    }
    # A failed maintenance model must not block indexing or user fact extraction.
    ok = True
    try:
        summary, end = context_rag.manage_memory(state)
        if summary and end > max(cursor, floor):
            _commit_session_summary(
                session_id, expected_cursor=cursor, expected_floor=floor,
                expected_prefix_digest=_message_prefix_digest(serialized, end),
                new_summary=summary, new_cursor=end,
            )
    except Exception:
        logger.exception("会话摘要维护失败")
        ok = False

    if is_memory_enabled():
        try:
            with _profile_lock:
                latest, _, end, pending = _pending_turns(session_id, "profile_cursor")
                if pending:
                    _update_learning_profile_from_messages(
                        messages_from_dict(pending), user_id=user_id,
                        task_id=latest.get("task_id"), session_id=session_id,
                    )
                    _advance_cursor(session_id, "profile_cursor", end)
        except Exception:
            logger.exception("学习画像维护失败")
            ok = False
        _index_pending_turns(session_id, raw.get("task_id"))
    return ok


def run_session_maintenance(session_id: str, *, user_id: str = "local_user") -> bool:
    """Coalesce overlapping jobs without losing a turn arriving during indexing."""
    with _maintenance_lock:
        if session_id in _MAINTAINING_SESSIONS:
            _PENDING_MAINTENANCE.add(session_id)
            return False
        _MAINTAINING_SESSIONS.add(session_id)

    while True:
        try:
            ok = _maintain_once(session_id, user_id)
        except Exception:
            logger.exception("会话后台维护失败")
            ok = False
        with _maintenance_lock:
            if session_id not in _PENDING_MAINTENANCE:
                _MAINTAINING_SESSIONS.discard(session_id)
                return ok
            _PENDING_MAINTENANCE.discard(session_id)


def _index_session_for_rag(
    session_id: str, task_id: Optional[str], messages: List[Dict[str, Any]],
    topic: str = "General", *, start_index: int = 0,
) -> bool:
    """Keep original message positions so repeated maintenance is idempotent."""
    from app.core.config import settings

    if not settings.RAG_ENABLED or not is_memory_enabled() or not task_id or not messages:
        return False

    from app.core.vector_store import index_session

    simple = []
    for message in messages:
        role = {"human": "user", "ai": "assistant"}.get(message.get("type"))
        content = message.get("content", message.get("data", {}).get("content"))
        if isinstance(content, list):
            content = "".join(
                str(c.get("text", "")) if isinstance(c, dict) else str(c) for c in content
            )
        simple.append({"role": role, "content": content or ""} if role else {})
    return index_session(
        session_id=session_id, task_id=task_id, messages=simple,
        topic=topic, start_index=start_index,
    )


# ============================================================
# 自动命名
# ============================================================

def _count_user_messages(messages: List[Dict[str, Any]]) -> int:
    """统计序列化消息里的用户消息数。

    兼容两种格式：
    - messages_to_dict 输出：{type: "human"/"ai", data: {content: ...}}
    - 扁平格式：{type/role: ..., content: ...}
    """
    count = 0
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        msg_type = m.get("type") or m.get("role")
        if msg_type not in ("human", "user"):
            continue
        content = m.get("content")
        if content is None and isinstance(m.get("data"), dict):
            content = m["data"].get("content")
        if isinstance(content, list):
            # 多模态/分块内容，视为非空即可
            has_text = any(
                str(c.get("text", "")).strip() if isinstance(c, dict) else str(c).strip()
                for c in content
            )
            if has_text:
                count += 1
        elif content and str(content).strip():
            count += 1
    return count


def _task_has_placeholder_title(task_id: str) -> bool:
    """判断任务标题是否仍为占位/未命名状态。"""
    for item in _load_task_index():
        if item.get("id") == task_id:
            return item.get("title") in _PLACEHOLDER_TITLES
    # 任务尚未入索引（纯草稿阶段），视为占位，允许后续自动命名
    return True


def _auto_title_worker(task_id: str) -> None:
    """后台线程执行：读取会话、生成标题、回写任务索引。"""
    try:
        from app.core.summary.generator import summary_generator

        # 汇总该任务下所有会话的用户消息作为标题依据
        sessions = list_task_sessions(task_id)
        all_messages: List[Dict[str, str]] = []
        for s in sessions:
            msgs = get_session_messages(s.get("session_id", ""))
            if not msgs:
                continue
            all_messages.extend(msgs.get("messages", []))

        title = summary_generator.generate_task_title(all_messages)
        if title and title not in _PLACEHOLDER_TITLES:
            # 仅当标题仍为占位时才回写，避免覆盖用户手动命名
            if _task_has_placeholder_title(task_id):
                update_task(task_id, title=title)
                print(f"✨ 已自动为任务 {task_id} 命名：{title}")
    except Exception as e:
        print(f"⚠️ 任务自动命名失败（{task_id}）：{e}")
    finally:
        _AUTO_TITLING_TASKS.discard(task_id)


def maybe_auto_title_task(task_id: Optional[str], messages: List[Dict[str, Any]]) -> None:
    """触发任务自动命名（幂等、异步、不阻塞主流程）。

    条件：
    1. 有 task_id 且标题仍为占位；
    2. 累计用户消息数达到阈值；
    3. 该任务当前没有正在进行的自动命名任务。

    通过线程池后台执行，绝不阻塞对话主流程。
    """
    if not task_id:
        return
    if _count_user_messages(messages or []) < AUTO_TITLE_MIN_USER_MSGS:
        return
    if task_id in _AUTO_TITLING_TASKS:
        return

    with _auto_title_lock:
        # 双重检查，防止并发进入
        if task_id in _AUTO_TITLING_TASKS:
            return
        if not _task_has_placeholder_title(task_id):
            return
        _AUTO_TITLING_TASKS.add(task_id)

    try:
        import concurrent.futures
        executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        executor.submit(_auto_title_worker, task_id)
    except Exception as e:
        _AUTO_TITLING_TASKS.discard(task_id)
        print(f"⚠️ 任务自动命名调度失败（{task_id}）：{e}")


# ==================== 防重复总结标记 ====================

def set_session_summarizing(session_id: str, is_summarizing: bool = True):
    """设置会话的总结中状态"""
    global _SUMMARIZING_SESSIONS
    if is_summarizing:
        _SUMMARIZING_SESSIONS.add(session_id)
    else:
        _SUMMARIZING_SESSIONS.discard(session_id)


def is_session_summarizing(session_id: str) -> bool:
    """检查会话是否正在生成总结中"""
    return session_id in _SUMMARIZING_SESSIONS


def load_session(session_id: str) -> Optional[Dict[str, Any]]:
    """
    Load a session from disk and reconstruct the AgentState.
    """
    json_path = _get_session_path(session_id)
    
    try:
        data = file_io.load_json(json_path)
    except FileNotFoundError:
        return None
        
    # Reconstruct Messages (List[Dict] -> List[BaseMessage])
    messages = messages_from_dict(data.get("messages", []))
    
    # Reconstruct Partial State
    # Note: We don't restore everything (like 'plan' or 'tutor_output'), 
    # just the persistent memory parts.
    return {
        "messages": messages,
        "task_id": data.get("task_id"),
        "session_id": data.get("session_id"),
        "current_topic": data.get("topic"),
        "conversation_summary": data.get("conversation_summary"),
        "summarized_msg_count": data.get("summarized_msg_count", 0),
        # created_at/updated_at can be handled by the caller or added here if needed
    }


def _infer_task_id(task_id: Optional[str], session_id: str) -> str:
    if task_id:
        return task_id
    if "__" in session_id:
        return session_id.split("__")[0]
    return "task_default"


def list_task_sessions(task_id: str) -> List[Dict[str, Any]]:
    """
    列出某个 task_id 下的所有会话元信息，按更新时间倒序。
    """
    if not os.path.exists(MEMORY_DIR):
        return []

    results: List[Dict[str, Any]] = []
    for filename in os.listdir(MEMORY_DIR):
        if not filename.endswith(".json"):
            continue
        session_id = filename[:-5]
        path = os.path.join(MEMORY_DIR, filename)
        try:
            data = file_io.load_json(path)
        except Exception:
            continue

        file_task_id = _infer_task_id(data.get("task_id"), data.get("session_id", session_id))
        if file_task_id != task_id:
            continue

        msgs = data.get("messages", [])
        results.append({
            "session_id": data.get("session_id", session_id),
            "task_id": file_task_id,
            "topic": data.get("topic", "General"),
            "last_updated": data.get("last_updated", ""),
            "message_count": len(msgs),
        })

    results.sort(key=lambda item: item.get("last_updated", ""), reverse=True)
    return results


def get_session_messages(session_id: str) -> Optional[Dict[str, Any]]:
    """
    返回某个 session 的消息列表（前端友好格式）。
    """
    path = _get_session_path(session_id)
    try:
        data = file_io.load_json(path)
    except FileNotFoundError:
        return None

    raw_messages = messages_from_dict(data.get("messages", []))
    normalized: List[Dict[str, Any]] = []

    for index, msg in enumerate(raw_messages):
        if isinstance(msg, HumanMessage):
            role = "user"
        elif isinstance(msg, AIMessage):
            role = "assistant"
        else:
            continue

        content = getattr(msg, "content", "") or ""
        ts = ""
        if isinstance(msg, BaseMessage):
            ts = (
                getattr(msg, "additional_kwargs", {}).get("timestamp")
                or data.get("last_updated", "")
                or ""
            )

        additional_kwargs = getattr(msg, "additional_kwargs", {}) or {}
        reply_metrics = additional_kwargs.get("reply_metrics")
        if not isinstance(reply_metrics, dict):
            reply_metrics = None

        provenance = read_search_report(additional_kwargs.get(SAVED_SEARCH_PROVENANCE)) if role == "assistant" else None
        measured_context = usage_from_reply(msg) if role == "assistant" else None
        normalized.append({
            "message_id": f"{session_id}-{index}",
            "role": role,
            "content": content,
            "timestamp": ts,
            "metrics": reply_metrics,
            "web_search": provenance.model_dump() if provenance and provenance.sources else None,
            "context_usage": measured_context.model_dump() if measured_context else None,
        })

    resolved_session_id = data.get("session_id", session_id)
    resolved_task_id = _infer_task_id(data.get("task_id"), resolved_session_id)
    return {
        "session_id": resolved_session_id,
        "task_id": resolved_task_id,
        "topic": data.get("topic", "General"),
        "last_updated": data.get("last_updated", ""),
        "messages": normalized,
    }


def attach_reply_metrics(session_id: str, metrics: Dict[str, Any]) -> bool:
    """Persist metrics on the latest assistant message without re-saving state."""

    path = _get_session_path(session_id)
    with _get_session_lock(session_id):
        try:
            data = file_io.load_json(path)
        except (FileNotFoundError, TypeError, ValueError):
            return False

        messages = data.get("messages")
        if not isinstance(messages, list):
            return False

        normalized_metrics = ReplyMetrics.model_validate(metrics).model_dump(exclude_unset=True)
        for raw_message in reversed(messages):
            if not isinstance(raw_message, dict) or raw_message.get("type") != "ai":
                continue
            message_data = raw_message.get("data")
            if not isinstance(message_data, dict):
                return False
            additional_kwargs = message_data.get("additional_kwargs")
            if not isinstance(additional_kwargs, dict):
                additional_kwargs = {}
                message_data["additional_kwargs"] = additional_kwargs
            additional_kwargs["reply_metrics"] = normalized_metrics
            file_io.save_json(data, path)
            return True
        return False


def get_daily_note(task_id: str, date: str) -> Dict[str, Any]:
    path = _get_daily_note_path(task_id, date)
    if not os.path.exists(path):
        return {
            "task_id": task_id,
            "date": date,
            "content": "",
            "updated_at": "",
        }
    return {
        "task_id": task_id,
        "date": date,
        "content": file_io.load_text(path),
        "updated_at": _file_updated_at(path),
    }


def save_daily_note(task_id: str, date: str, content: str) -> Dict[str, Any]:
    path = _get_daily_note_path(task_id, date)
    file_io.save_text(content, path)
    return {
        "task_id": task_id,
        "date": date,
        "content": content,
        "updated_at": _file_updated_at(path),
    }

def _load_task_plan(task_id: str) -> Dict[str, Any]:
    path = _get_task_plan_path(task_id)
    if not os.path.exists(path):
        return {}
    try:
        data = file_io.load_json(path)
        if isinstance(data, dict):
            if "plan" not in data and "nextSteps" in data:
                data["plan"] = data.get("nextSteps")
            data.pop("nextSteps", None)
            return data
        return {}
    except Exception:
        return {}


def _resolve_task_note_updated_at(plan_path: str, note_path: str) -> str:
    plan_ts = _file_updated_at(plan_path) if os.path.exists(plan_path) else ""
    note_ts = _file_updated_at(note_path) if os.path.exists(note_path) else ""
    return max(plan_ts, note_ts)

def get_task_plan_data(task_id: str) -> Dict[str, Any]:
    return _public_plan_fields(_load_task_plan(task_id))

def has_task_plan(task_id: str) -> bool:
    plan = _load_task_plan(task_id)
    if not plan:
        return False
    for key in (
        "taskTitle",
        "overallSummary",
        "coreKnowledge",
        "masteryLevel",
        "milestones",
        "plan",
    ):
        value = plan.get(key)
        if isinstance(value, list) and value:
            return True
        if isinstance(value, str) and value.strip():
            return True
    return False


def _without_notes(plan: Dict[str, Any]) -> Dict[str, Any]:
    """Strip old note mirrors from plans and embedded proposals, not from chat turns."""
    data = {key: value for key, value in plan.items() if key not in ("userNotes", "content")}
    for key in ("draft_plan", "_plan_session"):
        if isinstance(data.get(key), dict):
            data[key] = _without_notes(data[key])
    return data


def _public_plan_fields(plan: Dict[str, Any]) -> Dict[str, Any]:
    result = _without_notes(plan)
    result.pop(JD_PLAN_RECEIPTS_KEY, None)
    return result


def get_task_note(task_id: str) -> Dict[str, Any]:
    with _notes_lock:
        note_path = _get_task_note_path(task_id)
        data = _load_task_plan(task_id)
        # A deliberately empty Markdown file takes precedence over any legacy mirror.
        content = (file_io.load_text(note_path) if os.path.isfile(note_path)
                   else data.get("userNotes", data.get("content")) or "")
        return {
            **_public_plan_fields(data),
            "task_id": task_id,
            "content": content,
            "userNotes": content,
            "updated_at": _resolve_task_note_updated_at(_get_task_plan_path(task_id), note_path),
        }


def save_task_note(task_id: str, content: str) -> Dict[str, Any]:
    with _notes_lock:
        file_io.save_text(content, _get_task_note_path(task_id))
        # The Markdown file is the single writer for personal notes.
        data = _load_task_plan(task_id)
        cleaned = _without_notes(data)
        if cleaned != data:
            file_io.save_json(cleaned, _get_task_plan_path(task_id))
        return get_task_note(task_id)


def delete_task_note(task_id: str) -> bool:
    """Delete personal text without deleting steps, checklist or active draft."""
    with _notes_lock:
        data = _load_task_plan(task_id)
        cleaned = _without_notes(data)
        if cleaned != data:
            file_io.save_json(cleaned, _get_task_plan_path(task_id))
        try:
            os.remove(_get_task_note_path(task_id))
        except FileNotFoundError:
            return cleaned != data
        return True


def save_task_plan(task_id: str, plan: Dict[str, Any]) -> Dict[str, Any]:
    with _notes_lock:
        current = _load_task_plan(task_id)
        note_path = _get_task_note_path(task_id)
        legacy = current.get("userNotes", current.get("content"))
        if legacy and not os.path.exists(note_path):
            file_io.save_text(legacy, note_path)
        current.update({key: val for key, val in plan.items() if key != JD_PLAN_RECEIPTS_KEY})
        current["task_id"] = task_id
        current.pop("nextSteps", None)
        file_io.save_json(_without_notes(current), _get_task_plan_path(task_id))
        if plan.get("taskTitle") or plan.get("taskIcon"):
            update_task(task_id, title=plan.get("taskTitle"), icon=plan.get("taskIcon"))
        return get_task_note(task_id)


def list_task_timeline(task_id: str) -> List[Dict[str, Any]]:
    """
    按 task_id 聚合出“按天”的时间线数据。
    """
    sessions = list_task_sessions(task_id)
    grouped: Dict[str, Dict[str, Any]] = {}

    for session in sessions:
        date_key = _date_from_session_meta(session)
        bucket = grouped.setdefault(
            date_key,
            {
                "date": date_key,
                "session_count": 0,
                "message_count": 0,
                "last_updated": "",
            },
        )
        bucket["session_count"] += 1
        bucket["message_count"] += int(session.get("message_count", 0))
        current_latest = bucket.get("last_updated", "")
        this_updated = session.get("last_updated", "")
        if this_updated > current_latest:
            bucket["last_updated"] = this_updated

    timeline: List[Dict[str, Any]] = []
    for index, date_key in enumerate(sorted(grouped.keys(), reverse=True), start=1):
        bucket = grouped[date_key]
        note_sections = _read_daily_note_sections(task_id, date_key)
        key_learnings = note_sections.get("key_learnings", [])
        review_areas = note_sections.get("review_areas", [])

        if not key_learnings:
            key_learnings = [
                f"当日共 {bucket['session_count']} 个会话",
                f"累计 {bucket['message_count']} 条消息",
            ]

        timeline.append(
            {
                "id": str(index),
                "date": date_key,
                "display_date": _display_date(date_key),
                "key_learnings": key_learnings,
                "review_areas": review_areas,
                "session_count": bucket["session_count"],
                "message_count": bucket["message_count"],
                "last_updated": bucket.get("last_updated", ""),
            }
        )

    return timeline
