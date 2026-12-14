"""Add approved, sourced steps at the formal plan boundary without replacing other work."""

import hashlib
import json
import re
from datetime import datetime, timezone

from app.core import memory
from app.core.task_plan.generator import plan_signature
from app.utils import file_io


class PlanConflict(ValueError):
    pass


_VERSION_FIELDS = (
    "taskTitle", "taskIcon", "startDate", "totalDays", "totalHours",
    "overallSummary", "milestones", "coreKnowledge", "masteryLevel",
    "plan", "nextSteps", "draft_plan", "_plan_session",
)
_MAX_RECEIPTS = 24


def _strict_plan(goal: str) -> dict:
    try:
        plan = file_io.load_json(memory._get_task_plan_path(goal))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise PlanConflict("原学习计划暂不可读，未保存任何更改。") from exc
    if not isinstance(plan, dict):
        raise PlanConflict("原学习计划格式不支持安全追加，未保存任何更改。")
    return plan


def _revision(plan: dict) -> str:
    # The checklist and personal note mirrors are intentionally excluded.
    relevant = memory._without_notes({key: plan.get(key) for key in _VERSION_FIELDS})
    return hashlib.sha256(json.dumps(relevant, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _steps(plan: dict) -> list[str]:
    raw = plan.get("plan", plan.get("nextSteps"))
    if isinstance(raw, list) and all(isinstance(item, str) for item in raw):
        result = raw.copy()
    elif isinstance(raw, str):
        # Same separators as the existing workspace display.
        result = [part.strip() for part in re.split(r"\r?\n|[；;，,]+", raw) if part.strip()]
    elif raw is None:
        result = []
    else:
        raise PlanConflict("已有计划的步骤不是可安全追加的格式。")
    if not any(step.strip() for step in result) and isinstance(plan.get("overallSummary"), str) and plan["overallSummary"].strip():
        result = [plan["overallSummary"]]
    return result


def baseline(goal: str) -> tuple[str, list[str]]:
    with memory._notes_lock:
        plan = _strict_plan(goal)
        return _revision(plan), _steps(plan)


def _ledger(plan: dict) -> dict:
    ledger = plan.get(memory.JD_PLAN_RECEIPTS_KEY, {})
    if not isinstance(ledger, dict):
        raise PlanConflict("确认记录不可读，未重复写入正式计划。")
    return ledger


def _receipt(ledger: dict, run: str, approval: str) -> dict | None:
    record = ledger.get(run)
    if record is None:
        return None
    if (not isinstance(record, dict) or record.get("approval") != approval
            or type(record.get("added")) is not int or not isinstance(record.get("committed_at"), str)):
        raise PlanConflict("确认记录不匹配，未重复写入正式计划。")
    return {"added": record["added"], "committed_at": record["committed_at"]}


def receipt(goal: str, run: str, approval: str) -> dict | None:
    with memory._notes_lock:
        return _receipt(_ledger(_strict_plan(goal)), run, approval)


def append_once(goal: str, run: str, approval: str, expected: str, additions: list[str]) -> dict:
    """Commit under the normal plan writer's lock; persist steps and receipt together."""
    with memory._notes_lock:
        plan = _strict_plan(goal)
        ledger = _ledger(plan)
        already = _receipt(ledger, run, approval)
        if already:
            return already
        if _revision(plan) != expected:
            raise PlanConflict("现有正式计划或另一份草案已更新。请重新生成对照草案，旧版本未写入。")
        if not additions or len(ledger) >= _MAX_RECEIPTS:
            raise PlanConflict("没有可追加的新步骤，或本目标已达确认记录上限。")
        existing = _steps(plan)
        old_count = sum(bool(step.strip()) for step in existing)
        # If an old client left checklist indices beyond the visible steps,
        # don't let stale entries mark these newly appended steps complete.
        checks = plan.get("planChecklist")
        if isinstance(checks, dict):
            for index in range(old_count, old_count + len(additions)):
                checks.pop(str(index), None)
        plan["plan"] = [*existing, *additions]
        plan.setdefault("task_id", goal)
        plan["_plan_sig"] = plan_signature(plan)
        result = {"added": len(additions), "committed_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        ledger[run] = {**result, "approval": approval}
        plan[memory.JD_PLAN_RECEIPTS_KEY] = ledger
        # Same atomic writer as the existing formal plan, without reading or
        # rewriting the separate note and without altering unrelated drafts.
        file_io.save_json(plan, memory._get_task_plan_path(goal))
        return result
