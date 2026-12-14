"""记忆项聚合管理：枚举、单删、分类清空、一键清空与统计。

覆盖四类记忆：
1. profile  学习画像卡片（memory/learner_profiles/*.json 的 cards）
2. summary  会话摘要（memory/sessions/*.json 的 conversation_summary，仅清摘要、保留原始消息）
3. note     笔记（memory/notes/ 下的 .md；任务计划 JSON 不属于笔记，不在此列）
4. vector   跨会话向量记忆（memory/vector_store/{task_id}/，管理粒度为「按目标清空」）
"""

from __future__ import annotations

import datetime
import hashlib
import logging
import os
import re
import unicodedata
from typing import Any, Dict, List, Optional

from app.core import memory as memory_module
from app.utils import file_io

logger = logging.getLogger(__name__)

PROFILE_DIR = "memory/learner_profiles"
SESSIONS_DIR = memory_module.MEMORY_DIR
NOTES_DIR = memory_module.NOTES_DIR
VECTOR_STORE_DIR = "memory/vector_store"

ITEM_TYPES = ("profile", "summary", "note", "vector")

ITEM_TYPE_LABELS: Dict[str, str] = {
    "profile": "学习画像",
    "summary": "会话摘要",
    "note": "笔记",
    "vector": "跨会话向量记忆",
}


# ============================================================
# 内部工具
# ============================================================

def _card_id(learner_id: str, card: Dict[str, Any]) -> str:
    """为画像卡片生成稳定 ID：{learner_id}:{digest}。"""
    payload = f"{card.get('task_id')}|{card.get('fact_type')}|{card.get('fields')}|{card.get('ts', '')}"
    digest = hashlib.sha1(payload.encode("utf-8")).hexdigest()[:10]
    return f"{learner_id}:{digest}"


def _iter_profile_files() -> List[str]:
    if not os.path.isdir(PROFILE_DIR):
        return []
    return sorted(
        os.path.join(PROFILE_DIR, name)
        for name in os.listdir(PROFILE_DIR)
        if name.endswith(".json")
    )


def _iter_session_files() -> List[str]:
    if not os.path.isdir(SESSIONS_DIR):
        return []
    return sorted(
        os.path.join(SESSIONS_DIR, name)
        for name in os.listdir(SESSIONS_DIR)
        if name.endswith(".json")
    )


def _iter_note_files() -> List[str]:
    """收集 memory/notes/ 下全部 .md（会话笔记、任务笔记、每日笔记）。"""
    if not os.path.isdir(NOTES_DIR):
        return []
    notes: List[str] = []
    for root, _dirs, files in os.walk(NOTES_DIR):
        for name in files:
            if name.endswith(".md"):
                notes.append(os.path.join(root, name))
    # Older versions sometimes persisted the only copy in the plan JSON.
    task_dir = os.path.join(NOTES_DIR, "task")
    if os.path.isdir(task_dir):
        for name in os.listdir(task_dir):
            if not name.endswith(".json"):
                continue
            task_id = os.path.splitext(name)[0]
            note = os.path.join(task_dir, task_id + ".md")
            if not os.path.exists(note):
                plan = memory_module._load_task_plan(task_id)
                if plan != memory_module._without_notes(plan):
                    notes.append(note)
    return sorted(notes)


def _iter_vector_task_dirs() -> List[str]:
    if not os.path.isdir(VECTOR_STORE_DIR):
        return []
    return sorted(
        os.path.join(VECTOR_STORE_DIR, name)
        for name in os.listdir(VECTOR_STORE_DIR)
        if os.path.isdir(os.path.join(VECTOR_STORE_DIR, name))
    )


def _vector_entry_count(task_dir: str) -> int:
    metadata_path = os.path.join(task_dir, "metadata.json")
    if not os.path.exists(metadata_path):
        return 0
    try:
        metadata = file_io.load_json(metadata_path)
    except Exception:
        return 0
    return len(metadata) if isinstance(metadata, dict) else 0


def _mtime(path: str) -> str:
    try:
        return datetime.datetime.fromtimestamp(os.path.getmtime(path)).isoformat()
    except Exception:
        return ""


def _note_display_name(rel_path: str) -> str:
    """从笔记相对路径推断展示标题。"""
    parts = rel_path.split(os.sep)
    if len(parts) >= 3 and parts[0] == "daily":
        return f"每日笔记 · {parts[1]} · {os.path.splitext(parts[2])[0]}"
    if len(parts) >= 2 and parts[0] == "task":
        return f"任务笔记 · {os.path.splitext(parts[1])[0]}"
    return f"会话笔记 · {os.path.splitext(parts[0])[0]}"


# ============================================================
# 枚举
# ============================================================

def _list_profile_items() -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for path in _iter_profile_files():
        try:
            profile = file_io.load_json(path)
        except Exception:
            continue
        learner_id = profile.get("learner_id") or os.path.splitext(os.path.basename(path))[0]
        for card in profile.get("cards", []) or []:
            if not isinstance(card, dict):
                continue
            items.append({
                "id": _card_id(str(learner_id), card),
                "learner_id": learner_id,
                "fact_type": card.get("fact_type", ""),
                "fields": card.get("fields", {}),
                "ts": card.get("ts", ""),
                "source": card.get("source", ""),
            })
    return items


def _list_summary_items() -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for path in _iter_session_files():
        try:
            data = file_io.load_json(path)
        except Exception:
            continue
        summary = data.get("conversation_summary")
        if not summary:
            continue
        text = str(summary)
        items.append({
            "id": str(data.get("session_id") or os.path.splitext(os.path.basename(path))[0]),
            "session_id": data.get("session_id", ""),
            "task_id": data.get("task_id", ""),
            "topic": data.get("topic", "General"),
            "summary_length": len(text),
            "preview": text[:120],
            "updated_at": data.get("last_updated", ""),
        })
    return items


def _list_note_items() -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for path in _iter_note_files():
        rel_path = os.path.relpath(path, NOTES_DIR)
        items.append({
            "id": rel_path.replace(os.sep, "/"),
            "path": rel_path.replace(os.sep, "/"),
            "title": _note_display_name(rel_path),
            "updated_at": _mtime(path),
        })
    return items


def _list_vector_items() -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for task_dir in _iter_vector_task_dirs():
        task_id = os.path.basename(task_dir)
        count = _vector_entry_count(task_dir)
        metadata_path = os.path.join(task_dir, "metadata.json")
        items.append({
            "id": task_id,
            "task_id": task_id,
            "entries": count,
            "updated_at": _mtime(metadata_path) if os.path.exists(metadata_path) else _mtime(task_dir),
        })
    return items


def list_memory_items(item_type: str) -> List[Dict[str, Any]]:
    """按类型枚举记忆条目。"""
    if item_type == "profile":
        return _list_profile_items()
    if item_type == "summary":
        return _list_summary_items()
    if item_type == "note":
        return _list_note_items()
    if item_type == "vector":
        return _list_vector_items()
    raise ValueError(f"未知的记忆类型：{item_type}")


# ============================================================
# 单项删除
# ============================================================

def _delete_profile_item(item_id: str) -> bool:
    learner_id, _, digest = item_id.partition(":")
    if not learner_id or not digest:
        return False
    for path in _iter_profile_files():
        try:
            profile = file_io.load_json(path)
        except Exception:
            continue
        if profile.get("learner_id") != learner_id:
            continue
        cards = profile.get("cards", []) or []
        for index, card in enumerate(cards):
            if not isinstance(card, dict):
                continue
            if _card_id(str(learner_id), card) == item_id:
                cards.pop(index)
                profile["cards"] = cards
                file_io.save_json(profile, path)
                return True
        return False
    return False


def _mark_before_clear(path: str, key: str, *, task_id: Optional[str] = None, pending=False) -> bool:
    """Fence pending work at the saved transcript, never delete raw messages."""
    session_id = os.path.splitext(os.path.basename(path))[0]
    with memory_module._get_session_lock(session_id):
        try:
            data = file_io.load_json(path)
        except (FileNotFoundError, ValueError):
            return False
        if task_id and data.get("task_id") != task_id:
            return False
        exists = True
        if key == "summary_floor":
            exists = bool(data.get("conversation_summary"))
            if not exists and not pending:
                return False
            data["conversation_summary"] = None
            data["summarized_msg_count"] = 0
        data[key] = len(data.get("messages") or [])
        file_io.save_json(data, path)
        return exists


def _delete_summary_item(item_id: str) -> bool:
    return _mark_before_clear(memory_module._get_session_path(item_id), "summary_floor")


def _delete_note_item(item_id: str) -> bool:
    """只允许删除笔记目录内的相对路径；任务笔记还需清理旧版计划中的副本。"""
    parts = item_id.split("/")
    if not item_id.endswith(".md") or any(p in ("", ".", "..") for p in parts):
        return False
    base = os.path.realpath(NOTES_DIR)
    path = os.path.join(base, *parts)
    if os.path.realpath(path) != path:
        return False
    with memory_module._notes_lock:
        if len(parts) == 2 and parts[0] == "task":
            return memory_module.delete_task_note(parts[1][:-3])
        try:
            os.remove(path)
            return True
        except FileNotFoundError:
            return False


def _delete_vector_item(item_id: str, paths: Optional[List[str]] = None) -> bool:
    """同目标的后台维护、清除按相同顺序加锁，避免清除后回填。"""
    from app.core.vector_store import evict_store, task_index_lock

    with task_index_lock(item_id):
        for path in _iter_session_files() if paths is None else paths:
            _mark_before_clear(path, "vector_cursor", task_id=item_id)
        return evict_store(item_id, remove_files=True)


def delete_memory_item(item_type: str, item_id: str) -> bool:
    """删除单条记忆（vector 类型为按目标清空）。"""
    if item_type == "profile":
        with memory_module._profile_lock:
            return _delete_profile_item(item_id)
    if item_type == "summary":
        return _delete_summary_item(item_id)
    if item_type == "note":
        return _delete_note_item(item_id)
    if item_type == "vector":
        return _delete_vector_item(item_id)
    raise ValueError(f"未知的记忆类型：{item_type}")


# ============================================================
# 分类清空 / 一键清空
# ============================================================

def _clear_profile() -> int:
    with memory_module._profile_lock:
        for path in _iter_session_files():
            _mark_before_clear(path, "profile_cursor")
        return _remove_profile_cards()


def _remove_profile_cards() -> int:
    cleared = 0
    for path in _iter_profile_files():
        try:
            profile = file_io.load_json(path)
        except Exception:
            continue
        cards = profile.get("cards", []) or []
        if not cards:
            continue
        cleared += len(cards)
        profile["cards"] = []
        file_io.save_json(profile, path)
    return cleared


def _clear_summaries() -> int:
    return sum(
        _mark_before_clear(path, "summary_floor", pending=True)
        for path in _iter_session_files()
    )


def _clear_notes() -> int:
    with memory_module._notes_lock:
        return sum(_delete_note_item(item["id"]) for item in _list_note_items())


def _clear_vectors() -> int:
    # A queued first write may not have created the goal directory yet.
    groups = {os.path.basename(path): [] for path in _iter_vector_task_dirs()}
    for path in _iter_session_files():
        try:
            goal = file_io.load_json(path).get("task_id")
        except (FileNotFoundError, ValueError):
            continue
        if goal:
            groups.setdefault(goal, []).append(path)
    return sum(_delete_vector_item(goal, paths) for goal, paths in groups.items())


def clear_memory_category(item_type: str) -> int:
    """清空某一类记忆，返回清除数量（vector 为目标数）。"""
    if item_type == "profile":
        cleared = _clear_profile()
    elif item_type == "summary":
        cleared = _clear_summaries()
    elif item_type == "note":
        cleared = _clear_notes()
    elif item_type == "vector":
        cleared = _clear_vectors()
    else:
        raise ValueError(f"未知的记忆类型：{item_type}")
    logger.info("[Memory] 清空 %s 完成，共 %s 项", item_type, cleared)
    return cleared


def clear_all_memory() -> Dict[str, int]:
    """一键清空全部四类记忆，返回分类计数。"""
    result = {
        "profile_cards": _clear_profile(),
        "summaries": _clear_summaries(),
        "notes": _clear_notes(),
        "vector_tasks": _clear_vectors(),
    }
    logger.info("[Memory] 一键清空完成：%s", result)
    return result


# ============================================================
# 统计
# ============================================================

def get_memory_stats() -> Dict[str, Any]:
    """聚合统计（供问号提示框与设置接口）。"""
    profile_items = _list_profile_items()
    summary_items = _list_summary_items()
    note_items = _list_note_items()
    vector_items = _list_vector_items()

    vector_entries = sum(int(item.get("entries", 0)) for item in vector_items)

    timestamps: List[str] = []
    for item in profile_items:
        if item.get("ts"):
            timestamps.append(str(item["ts"]))
    for item in summary_items:
        if item.get("updated_at"):
            timestamps.append(str(item["updated_at"]))
    for item in note_items:
        if item.get("updated_at"):
            timestamps.append(str(item["updated_at"]))
    for item in vector_items:
        if item.get("updated_at"):
            timestamps.append(str(item["updated_at"]))
    last_updated = max(timestamps) if timestamps else None

    return {
        "profile_cards": len(profile_items),
        "session_summaries": len(summary_items),
        "notes": len(note_items),
        "vector_entries": vector_entries,
        "vector_tasks": len(vector_items),
        "last_updated": last_updated,
    }


# The current desktop app is single-user. Unlike the legacy admin list, these
# endpoints use the same profile and goal boundaries as the tutor itself.
_LOCAL_LEARNER = "local_user"


def _display_text(value: object) -> str:
    if not isinstance(value, str):
        return ""
    value = unicodedata.normalize("NFKC", value)
    value = re.sub(r"[\x00-\x1f\x7f]", " ", value)
    value = value.replace("**", "").replace("__", "").replace("`", "")
    return re.sub(r"\s+", " ", value).strip(" :;,.，。；：")[:180]


def _presentation(card: dict, task_id: str | None) -> dict | None:
    goal, kind = card.get("task_id"), card.get("fact_type")
    if not isinstance(kind, str) or (goal and goal != task_id):
        return None
    fields = card.get("fields")
    if not isinstance(fields, dict):
        return None
    scope = "goal" if goal else ("shared" if kind == "preference" else "legacy")
    field = {"goal": "subject", "preference": "style", "skill_state": "topic",
             "misconception": "topic", "progress": "milestone"}.get(kind)
    value = _display_text(fields.get(field)) if field else ""
    if not value and scope == "legacy":
        value = next((_display_text(v) for k, v in fields.items()
                      if k != "level" and _display_text(v)), "")
    if not value:
        return None
    labels = {"goal": "学习目标", "preference": "陪练偏好", "misconception": "易混淆", "progress": "学习进度"}
    label = labels.get(kind, "历史记录")
    if kind == "skill_state":
        label = {"weak": "待巩固", "mastered": "已掌握"}.get(str(fields.get("level")), "能力记录")
    # Same canonical topic in the same scope is shown as one item. The newest
    # state supplies the label; its duplicates are not modified by a read.
    key = (scope, str(kind), value.casefold())
    evidence_date = str(card.get("ts") or "")
    return {"id": _card_id(_LOCAL_LEARNER, card), "scope": scope, "label": label,
            "text": value, "recorded_at": evidence_date, "_group": key}


def _local_cards() -> tuple[dict, list]:
    from app.core.profile_store import load_profile
    profile = load_profile(_LOCAL_LEARNER)
    return profile, list(profile.get("cards") or [])


def personalization_items(task_id: str | None) -> list[Dict[str, Any]]:
    _, cards = _local_cards()
    items: dict[tuple, dict] = {}
    for card in cards:
        row = _presentation(card, task_id) if isinstance(card, dict) else None
        if not row:
            continue
        key = row.pop("_group")
        previous = items.get(key)
        if not previous or row["recorded_at"] >= previous["recorded_at"]:
            items[key] = row
    return sorted(items.values(), key=lambda row: row["recorded_at"], reverse=True)


def _fence_profile(task_id: str | None, paths: list[str]) -> None:
    for path in paths:
        _mark_before_clear(path, "profile_cursor", task_id=task_id)


def forget_personalization_item(task_id: str | None, item_id: str) -> bool:
    from app.core.profile_store import save_profile

    with memory_module._profile_lock:
        profile, cards = _local_cards()
        presented = personalization_items(task_id)
        selected = next((row for row in presented if row["id"] == item_id), None)
        if not selected:
            return False
        rows = [(_presentation(card, task_id) if isinstance(card, dict) else None) for card in cards]
        key = next(row["_group"] for row in rows if row and row["id"] == item_id)
        if selected["scope"] != "legacy":
            _fence_profile(task_id if selected["scope"] == "goal" else None, _iter_session_files())
        profile["cards"] = [card for card, row in zip(cards, rows) if not row or row["_group"] != key]
        save_profile(profile)
        return True


def forget_goal_personalization(task_id: str) -> dict:
    """Evict only the goal's stored profile and cross-chat index, not sources."""
    from app.core.profile_store import save_profile
    from app.core.vector_store import task_index_lock

    # No model calls under these locks. Maintenance releases the profile lock
    # before acquiring the index lock; each operation shares its write fence.
    with memory_module._profile_lock, task_index_lock(task_id):
        paths = _iter_session_files()
        _fence_profile(task_id, paths)
        profile, cards = _local_cards()
        remaining = [card for card in cards if not isinstance(card, dict) or card.get("task_id") != task_id]
        if len(remaining) != len(cards):
            profile["cards"] = remaining
            save_profile(profile)
        cleared_index = _delete_vector_item(task_id, paths)
    return {"profile_cards": len(cards) - len(remaining), "cross_chat_index": cleared_index}
