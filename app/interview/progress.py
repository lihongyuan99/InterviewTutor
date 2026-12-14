"""学习进度与复习调度。

存储每道题的掌握度、评分与下次复习时间。首版使用简单分箱规则
（Handoff §11），不引入复杂间隔重复算法：

- L1-L2：次日复习
- L3：3 天后复习
- L4：7 天后复习
- L5：14 天后复习
"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional

from app.interview.models import QuestionProgress
from app.utils.file_io import save_json

# 进度存储目录（与用户对话记忆 memory/vector_store 物理隔离）
PROGRESS_DIR = "memory/interview_progress"
GOAL_PROGRESS_DIR = "memory/interview_goal_progress"
_write_lock = threading.Lock()

# 等级 -> 复习间隔天数
_REVIEW_INTERVAL_DAYS = {
    1: 1,
    2: 1,
    3: 3,
    4: 7,
    5: 14,
}


def _user_file(user_id: str) -> Path:
    """用户进度文件路径。"""
    safe = user_id.replace("/", "_").replace("..", "_")
    return Path(PROGRESS_DIR) / f"{safe}.json"


def _load_all(user_id: str) -> Dict[str, dict]:
    path = _user_file(user_id)
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def _save_all(user_id: str, data: Dict[str, dict]) -> None:
    path = _user_file(user_id)
    save_json(data, str(path))


def _next_review_at(level: int, now: Optional[datetime] = None) -> str:
    now = now or datetime.now()
    days = _REVIEW_INTERVAL_DAYS.get(level, 1)
    return (now + timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")


def _study_days(existing: dict, now: str) -> list[str]:
    days = set(existing.get("study_days", []))
    if existing.get("last_reviewed_at"):
        days.add(existing["last_reviewed_at"][:10])
    days.add(now[:10])
    return sorted(days)


def _record(
    data: dict, user_id: str, goal_id: Optional[str], question_id: str,
    overall_level: int, scores: Dict[str, int], missing_points: List[str],
    mastery_delta: float, attempt_id: Optional[str],
) -> tuple[QuestionProgress, bool]:
    existing = data.get(question_id, {})
    ids = list(existing.get("applied_attempt_ids", []))
    if attempt_id and attempt_id in ids:
        return QuestionProgress(**existing), False
    if attempt_id:
        ids.append(attempt_id)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    mastery = ((float(existing.get("mastery", 0.0)) + overall_level / 5.0) * 0.5
               + mastery_delta)
    data[question_id] = {
        "user_id": user_id, "goal_id": goal_id, "question_id": question_id,
        "attempts": int(existing.get("attempts", 0)) + 1,
        "best_level": max(int(existing.get("best_level", 0)), overall_level),
        "last_level": overall_level, "last_scores": scores, "missing_points": missing_points,
        "last_reviewed_at": now, "study_days": _study_days(existing, now),
        "next_review_at": _next_review_at(overall_level),
        "mastery": round(max(0.0, min(mastery, 1.0)), 3),
        "applied_attempt_ids": ids,
    }
    return QuestionProgress(**data[question_id]), True


class ProgressStore:
    """题目掌握度与复习调度的读写。"""

    def __init__(self, user_id: str = "local_user"):
        self.user_id = user_id
        self._data = _load_all(user_id)

    def get(self, question_id: str) -> Optional[QuestionProgress]:
        raw = self._data.get(question_id)
        if not raw:
            return None
        return QuestionProgress(**raw)

    def all(self) -> List[QuestionProgress]:
        return [QuestionProgress(**raw) for raw in self._data.values()]

    def review_queue(self, limit: int = 20) -> List[QuestionProgress]:
        """返回到期待复习的题目（next_review_at <= 当前时间）。"""
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        due = [
            p
            for p in self.all()
            if p.next_review_at and p.next_review_at <= now
        ]
        due.sort(key=lambda p: p.next_review_at)
        return due[:limit]

    def record_attempt(
        self, question_id: str, overall_level: int, scores: Dict[str, int],
        missing_points: List[str], mastery_delta: float = 0.0, *,
        attempt_id: Optional[str] = None,
    ) -> QuestionProgress:
        with _write_lock:
            self._data = _load_all(self.user_id)
            result, changed = _record(self._data, self.user_id, None, question_id, overall_level,
                                      scores, missing_points, mastery_delta, attempt_id)
            if changed:
                _save_all(self.user_id, self._data)
            return result


def _goal_file(user_id: str) -> Path:
    safe = user_id.replace("/", "_").replace("..", "_")
    return Path(GOAL_PROGRESS_DIR) / f"{safe}.json"


def _load_goal_data(user_id: str) -> Dict[str, dict]:
    path = _goal_file(user_id)
    if not path.exists():
        return {"schema_version": 2, "goals": {}}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {"schema_version": 2, "goals": {}}
    if not isinstance(raw, dict) or not isinstance(raw.get("goals"), dict):
        return {"schema_version": 2, "goals": {}}
    return raw


def _save_goal_data(user_id: str, data: Dict[str, dict]) -> None:
    path = _goal_file(user_id)
    save_json(data, str(path))


class GoalProgressStore:
    """Goal-scoped v2 progress store; the legacy progress file remains untouched."""

    def __init__(self, user_id: str = "local_user", goal_id: str = ""):
        if not goal_id:
            raise ValueError("goal_id is required")
        self.user_id = user_id
        self.goal_id = goal_id
        self._document = _load_goal_data(user_id)
        goals = self._document.setdefault("goals", {})
        self._data = goals.setdefault(goal_id, {})

    def get(self, question_id: str) -> Optional[QuestionProgress]:
        raw = self._data.get(question_id)
        return QuestionProgress(**raw) if raw else None

    def all(self) -> List[QuestionProgress]:
        return [QuestionProgress(**raw) for raw in self._data.values()]

    def review_queue(self, limit: int = 20) -> List[QuestionProgress]:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        due = [p for p in self.all() if p.next_review_at and p.next_review_at <= now]
        due.sort(key=lambda p: (p.next_review_at, p.mastery))
        return due[:limit]

    def record_attempt(
        self, question_id: str, overall_level: int, scores: Dict[str, int],
        missing_points: List[str], mastery_delta: float = 0.0, *,
        attempt_id: Optional[str] = None,
    ) -> QuestionProgress:
        with _write_lock:
            self._document = _load_goal_data(self.user_id)
            self._data = self._document.setdefault("goals", {}).setdefault(self.goal_id, {})
            result, changed = _record(self._data, self.user_id, self.goal_id, question_id, overall_level,
                                      scores, missing_points, mastery_delta, attempt_id)
            if changed:
                _save_goal_data(self.user_id, self._document)
            return result


def list_all_goal_progress(user_id: str = "local_user") -> List[QuestionProgress]:
    document = _load_goal_data(user_id)
    result: List[QuestionProgress] = []
    for entries in document.get("goals", {}).values():
        if isinstance(entries, dict):
            result.extend(QuestionProgress(**raw) for raw in entries.values())
    return result
