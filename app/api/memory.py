"""记忆设置与管理 API（挂载于 /api/v1/memory）。

路由契约：
    GET    /settings                     -> {enabled, updated_at, stats}
    PUT    /settings                     -> body {enabled: bool}
    GET    /items?type=profile|summary|note|vector
    DELETE /items/{item_type}/{item_id}   -> {deleted: bool}
    POST   /clear-category               -> body {type}
    POST   /clear-all                    -> {cleared: {...}}
"""

import logging

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.core import memory, memory_manager
from app.core.memory_settings import (
    load_memory_settings,
    save_memory_settings,
)

router = APIRouter()
logger = logging.getLogger(__name__)


class MemorySettingsUpdate(BaseModel):
    enabled: bool


class MemoryCategoryClear(BaseModel):
    type: str


def _settings_payload() -> dict:
    settings = load_memory_settings()
    return {
        "enabled": settings.enabled,
        "updated_at": settings.updated_at,
        "stats": memory_manager.get_memory_stats(),
    }


@router.get("/settings")
async def get_memory_settings():
    return _settings_payload()


@router.put("/settings")
async def update_memory_settings(payload: MemorySettingsUpdate):
    settings = save_memory_settings(payload.enabled)
    logger.info("[Memory] 记忆开关切换为 %s", "启用" if settings.enabled else "停用")
    return _settings_payload()


def _validate_item_type(item_type: str) -> str:
    if item_type not in memory_manager.ITEM_TYPES:
        allowed = ", ".join(memory_manager.ITEM_TYPES)
        raise HTTPException(
            status_code=422,
            detail=f"未知的记忆类型：{item_type}（允许：{allowed}）",
        )
    return item_type


@router.get("/items")
async def list_memory_items(type: str = Query(...)):
    _validate_item_type(type)
    return {"type": type, "items": memory_manager.list_memory_items(type)}


@router.delete("/items/{item_type}/{item_id:path}")
async def delete_memory_item(item_type: str, item_id: str):
    _validate_item_type(item_type)
    deleted = memory_manager.delete_memory_item(item_type, item_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="记忆条目不存在或已删除")
    logger.info("[Memory] 删除记忆条目 %s/%s", item_type, item_id)
    return {"deleted": True, "type": item_type, "id": item_id}


@router.post("/clear-category")
async def clear_memory_category(payload: MemoryCategoryClear):
    _validate_item_type(payload.type)
    cleared = memory_manager.clear_memory_category(payload.type)
    return {"type": payload.type, "cleared": cleared}


@router.post("/clear-all")
async def clear_all_memory():
    cleared = memory_manager.clear_all_memory()
    return {"cleared": cleared}


def _goal_scope(task_id: str | None) -> str | None:
    if task_id is None:
        return None
    task = memory.get_task(task_id)
    if not task or task.get("kind") != "interview_goal":
        raise HTTPException(status_code=404, detail="找不到这个面试目标。")
    return task_id


@router.get("/personalization")
def get_personalization(task_id: str | None = Query(default=None, pattern=r"^[A-Za-z0-9_-]{1,128}$")):
    scope = _goal_scope(task_id)
    return {"enabled": load_memory_settings().enabled, "items": memory_manager.personalization_items(scope)}


@router.put("/personalization")
def set_personalization(payload: MemorySettingsUpdate):
    return {"enabled": save_memory_settings(payload.enabled).enabled}


@router.delete("/personalization/items/{item_id}")
def forget_personalization_item(
    item_id: str,
    task_id: str | None = Query(default=None, pattern=r"^[A-Za-z0-9_-]{1,128}$"),
):
    scope = _goal_scope(task_id)
    if not memory_manager.forget_personalization_item(scope, item_id):
        raise HTTPException(status_code=404, detail="这条记录已更新或不在当前范围。")
    return {"deleted": True}


@router.delete("/personalization/goals/{task_id}")
def forget_goal_personalization(task_id: str):
    return memory_manager.forget_goal_personalization(_goal_scope(task_id))
