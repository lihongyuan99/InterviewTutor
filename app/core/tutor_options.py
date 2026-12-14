"""Validated, per-reply controls for the visible tutor model only."""

from contextvars import ContextVar
from dataclasses import dataclass
import hashlib
import json
import secrets
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field

from app.core.config import settings
from app.core.llm_settings import ProviderConfig, active_provider, load_llm_settings
from app.core.magpie_gateway import APP_TAG_KEY, is_magpie, local_origin

Effort = Literal["none", "low", "high", "max"]
_EFFECTS: tuple[Effort, ...] = ("none", "low", "high", "max")
_VISIBLE_ROLES = {"tutor", "aggregator", "chitchat"}
_FLASH = "workbuddy/deepseek-v4.1-flash"
_THINKING_OUTPUT = 4096  # Verified total output budget (thinking + final answer).
_CONTEXT_OPTIONS = (8192, 16384, 32768)
_REVISION_KEY = secrets.token_bytes(32)


class TutorOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str = Field(pattern=r"^[a-f0-9]{32}$")
    model_id: str = Field(min_length=1, max_length=200)
    effort: Effort | None = None
    context_window: int | None = Field(default=None, strict=True)


class ModelChoices(BaseModel):
    id: str
    name: str
    effort_levels: list[Effort] = Field(default_factory=list)
    provider_context: int | None = None
    context_windows: list[int] = Field(default_factory=list)


class TutorCatalog(BaseModel):
    revision: str
    provider_name: str
    default_model: str
    default_window: int
    default_output_budget: int
    thinking_output_budget: int = _THINKING_OUTPUT
    models: list[ModelChoices]


@dataclass(frozen=True)
class TutorInvocation:
    provider: ProviderConfig
    effort: Effort | None
    context_window: int | None


tutor_invocation: ContextVar[TutorInvocation | None] = ContextVar("tutor_invocation", default=None)


def visible_invocation(role: str) -> TutorInvocation | None:
    return tutor_invocation.get() if role in _VISIBLE_ROLES else None


def _revision(provider: ProviderConfig) -> str:
    payload = json.dumps(provider.model_dump(), sort_keys=True).encode()
    return hashlib.blake2b(payload, key=_REVISION_KEY, digest_size=16).hexdigest()


def _direct(model_id: str) -> bool:
    lower = model_id.lower()
    return lower not in {"auto", "default"} and not lower.startswith(("auto/", "group/", "routing/"))


def _gateway(provider: ProviderConfig) -> str | None:
    if not is_magpie(provider.id):
        return None
    try:
        return local_origin(provider.api_base_url)
    except ValueError:
        return None


async def _catalog_models(provider: ProviderConfig) -> dict[str, dict]:
    base = _gateway(provider)
    if not base:
        return {}
    try:
        async with httpx.AsyncClient(base_url=base, trust_env=False, follow_redirects=False,
                                     timeout=httpx.Timeout(2, connect=.8)) as client:
            hello = (await client.get("/api/hello")).raise_for_status().json()
            if not isinstance(hello, dict) or hello.get("name") != "magpie":
                return {}
            result = (await client.get("/v1/models", headers={
                "Authorization": "Bearer " + (provider.api_key or APP_TAG_KEY)
            })).raise_for_status().json()
        return {m["id"]: m for m in result.get("data", [])
                if isinstance(m, dict) and isinstance(m.get("id"), str) and _direct(m["id"])}
    except (httpx.HTTPError, AttributeError, TypeError, ValueError):
        return {}


async def _choices(provider: ProviderConfig) -> TutorCatalog:
    metadata = await _catalog_models(provider)
    models = []
    for entry in provider.models:
        raw = metadata.get(entry.id, {})
        # An unverified gateway model is not a per-turn alternate.
        if entry.id != provider.active_model and (not _direct(entry.id) or (is_magpie(provider.id) and not raw)):
            continue
        model_cap = raw.get("context_window")
        cap = model_cap if type(model_cap) is int and model_cap >= 4096 else None
        valid_effort = (entry.id == _FLASH and raw.get("owned_by") == "workbuddy"
                        and provider.protocol == "anthropic" and type(raw.get("max_output_tokens")) is int
                        and raw["max_output_tokens"] >= _THINKING_OUTPUT
                        and (provider.max_tokens is None or provider.max_tokens >= _THINKING_OUTPUT)
                        and settings.CHAT_CONTEXT_WINDOW_TOKENS >= 8192)
        levels = raw.get("reasoning_levels") if valid_effort else None
        models.append(ModelChoices(
            id=entry.id, name=entry.name, provider_context=cap,
            effort_levels=[x for x in _EFFECTS if isinstance(levels, list) and x in levels],
            context_windows=[x for x in _CONTEXT_OPTIONS if cap and x <= cap
                             and x != settings.CHAT_CONTEXT_WINDOW_TOKENS],
        ))
    return TutorCatalog(revision=_revision(provider), provider_name=provider.name,
                        default_model=provider.active_model, default_window=settings.CHAT_CONTEXT_WINDOW_TOKENS,
                        default_output_budget=visible_output_budget(provider.max_tokens, None), models=models)


async def tutor_catalog() -> TutorCatalog:
    return await _choices(active_provider(load_llm_settings()))


async def validate_tutor_options(options: TutorOptions | None) -> TutorInvocation | None:
    if options is None:
        return None
    provider = active_provider(load_llm_settings())
    if options.revision != _revision(provider):
        raise ValueError("模型或账号设置已变更，请重新选择本轮选项。")
    catalog = await _choices(provider)
    selection = next((item for item in catalog.models if item.id == options.model_id), None)
    if not selection or not _direct(selection.id):
        raise ValueError("这个模型不在当前服务可用的导师模型列表中。")
    if options.effort is not None and options.effort not in selection.effort_levels:
        raise ValueError("当前模型的思考档不可用，请重新选择或使用默认。")
    if options.context_window is not None and options.context_window not in selection.context_windows:
        raise ValueError("当前模型没有这个项目上下文档位。")
    return TutorInvocation(provider.model_copy(deep=True, update={"active_model": selection.id}),
                           options.effort, options.context_window)


def visible_output_budget(configured: int | None, effort: Effort | None) -> int:
    local_budget = _THINKING_OUTPUT if effort in ("low", "high", "max") else 2000
    return local_budget if configured is None else min(configured, local_budget)
