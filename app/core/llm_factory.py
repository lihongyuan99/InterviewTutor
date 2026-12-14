"""Create LangChain chat models from the active user configuration."""

from __future__ import annotations

import ipaddress
from functools import cached_property, lru_cache
import threading
from typing import Any, Literal
from urllib.parse import urlparse

import httpx
from langchain_core.messages import AIMessage

from app.core.llm_settings import active_provider, load_llm_settings
from app.core.magpie_gateway import APP_TAG_KEY, api_root, is_magpie, local_origin, verify_local
from app.core.reply_metrics import get_active_reply_metrics_callback
from app.core.tutor_options import visible_invocation, visible_output_budget


class ModelConfigurationError(RuntimeError):
    """Raised when the selected provider cannot be initialized."""


ModelRole = Literal[
    "general",
    "router",
    "tutor",
    "judge",
    "inquiry",
    "aggregator",
    "chitchat",
    "plan",
    "summary",
    "maintenance",
]


_ROLE_MAX_TOKENS: dict[ModelRole, int | None] = {
    "general": None,
    "router": 256,
    "tutor": 2000,
    "judge": 512,
    "inquiry": 256,
    "aggregator": 1600,
    "chitchat": 256,
    "plan": 2000,
    "summary": 2000,
    "maintenance": 512,
}
_LOCAL_NON_THINKING_ROLES: set[ModelRole] = {
    "router",
    "judge",
    "inquiry",
    "aggregator",
    "chitchat",
    "plan",
    "summary",
    "maintenance",
}

_http_clients_lock = threading.Lock()
_http_clients: dict[tuple[str, bool], tuple[httpx.Client, httpx.AsyncClient]] = {}


def _is_loopback_url(url: str) -> bool:
    """Return whether an HTTP endpoint uses a loopback-only hostname."""

    try:
        hostname = urlparse(url).hostname
    except ValueError:
        return False
    if not hostname:
        return False

    hostname = hostname.rstrip(".").lower()
    if hostname == "localhost" or hostname.endswith(".localhost"):
        return True

    try:
        return ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False


def _get_http_clients(
    base_url: str,
    *,
    trust_env: bool,
) -> tuple[httpx.Client, httpx.AsyncClient]:
    """Reuse connection pools without sharing request-scoped callbacks."""

    key = (base_url.rstrip("/"), trust_env)
    with _http_clients_lock:
        clients = _http_clients.get(key)
        if clients is None:
            clients = (
                httpx.Client(trust_env=trust_env),
                httpx.AsyncClient(trust_env=trust_env),
            )
            _http_clients[key] = clients
        return clients


@lru_cache(maxsize=1)
def _loopback_anthropic():
    """Retain LangChain protocol handling but never proxy local gateway secrets."""
    import anthropic
    from langchain_anthropic import ChatAnthropic

    class LoopbackAnthropic(ChatAnthropic):
        @cached_property
        def _client(self):
            client, _ = _get_http_clients(str(self.anthropic_api_url), trust_env=False)
            return anthropic.Anthropic(**self._client_params, http_client=client)

        @cached_property
        def _async_client(self):
            _, client = _get_http_clients(str(self.anthropic_api_url), trust_env=False)
            return anthropic.AsyncAnthropic(**self._client_params, http_client=client)

    return LoopbackAnthropic


async def close_http_clients() -> None:
    """Close all shared clients during application shutdown."""

    with _http_clients_lock:
        clients = list(_http_clients.values())
        _http_clients.clear()

    for sync_client, async_client in clients:
        try:
            sync_client.close()
        except Exception:
            pass
        try:
            await async_client.aclose()
        except Exception:
            pass


def create_chat_model(
    *,
    temperature: float | None = None,
    max_tokens: int | None = None,
    streaming: bool = False,
    role: ModelRole = "general",
    max_retries: int | None = None,
):
    override = visible_invocation(role) if streaming else None
    provider = override.provider if override else active_provider(load_llm_settings())
    magpie = is_magpie(provider.id)
    api_key, base_url = provider.api_key, provider.api_base_url
    if magpie:
        try:
            origin = local_origin(base_url)
            verify_local(origin)
        except ValueError as exc:
            raise ModelConfigurationError(str(exc)) from exc
        base_url = api_root(origin, provider.protocol)
        api_key = api_key or APP_TAG_KEY
    if not api_key:
        raise ModelConfigurationError(
            f"模型服务“{provider.name}”尚未配置 API 密钥，请在系统设置中补充"
        )

    # Inheritance is not 0: a blank Magpie temperature must suppress even
    # call-site sampling defaults rather than silently replacing them.
    selected_temperature = (
        None if magpie and provider.temperature is None
        else provider.temperature if temperature is None else temperature
    )
    token_limits = [provider.max_tokens] if provider.max_tokens is not None else []
    role_limit = _ROLE_MAX_TOKENS[role]
    if override and override.effort in {"low", "high", "max"}:
        role_limit = visible_output_budget(provider.max_tokens, override.effort)
    if role_limit is not None:
        token_limits.append(role_limit)
    if max_tokens is not None:
        if max_tokens < 1:
            raise ModelConfigurationError("任务输出上限必须大于 0。")
        token_limits.append(max_tokens)
    selected_max_tokens = min(token_limits) if token_limits else None
    if provider.protocol == "anthropic" and selected_max_tokens is None:
        # Messages generation expects a positive max_tokens. Do not depend
        # on a LangChain-injected model default or send a zero-token request.
        selected_max_tokens = visible_output_budget(None, None)
    metrics_callback = get_active_reply_metrics_callback()
    selected_max_retries = 2 if max_retries is None else max(0, max_retries)
    is_local = bool(base_url) and _is_loopback_url(base_url)

    if provider.protocol in {"openai_compatible", "openai_responses"}:
        try:
            from langchain_openai import ChatOpenAI
        except ImportError as exc:
            raise ModelConfigurationError(
                "缺少 langchain-openai，无法使用 OpenAI 协议"
            ) from exc

        kwargs: dict[str, Any] = {
            "model": provider.active_model,
            "api_key": api_key,
            "streaming": streaming,
            "use_responses_api": provider.protocol == "openai_responses",
            "max_retries": selected_max_retries,
        }
        if selected_temperature is not None:
            kwargs["temperature"] = selected_temperature
        if metrics_callback is not None:
            kwargs["callbacks"] = [metrics_callback]
        if streaming:
            # Ask OpenAI-compatible streaming servers to include the final
            # usage block so per-reply token accounting remains available.
            kwargs["stream_usage"] = True
        extra_body: dict[str, Any] = {}
        if selected_max_tokens is not None:
            if provider.protocol == "openai_responses":
                # ChatOpenAI maps this alias to Responses API's max_output_tokens.
                kwargs["max_tokens"] = selected_max_tokens
            else:
                # Keep Chat Completions compatibility where only max_tokens is supported.
                extra_body["max_tokens"] = selected_max_tokens
        if is_local and role in _LOCAL_NON_THINKING_ROLES:
            extra_body["chat_template_kwargs"] = {"enable_thinking": False}
        if extra_body:
            kwargs["extra_body"] = extra_body
        if base_url:
            kwargs["base_url"] = base_url
            sync_client, async_client = _get_http_clients(
                base_url,
                trust_env=not is_local,
            )
            kwargs["http_client"] = sync_client
            kwargs["http_async_client"] = async_client
        return ChatOpenAI(**kwargs)

    if provider.protocol == "anthropic":
        try:
            from langchain_anthropic import ChatAnthropic
        except ImportError as exc:
            raise ModelConfigurationError(
                "缺少 langchain-anthropic，无法使用 Anthropic 协议"
            ) from exc

        kwargs = {
            "model": provider.active_model,
            "api_key": api_key,
            "max_tokens": selected_max_tokens,
            "max_retries": selected_max_retries,
            "streaming": streaming,
        }
        if selected_temperature is not None:
            kwargs["temperature"] = selected_temperature
        if metrics_callback is not None:
            kwargs["callbacks"] = [metrics_callback]
        if base_url:
            kwargs["base_url"] = base_url
        if override and override.effort == "none":
            kwargs["thinking"] = {"type": "disabled"}
        elif override and override.effort is not None:
            kwargs["thinking"] = {"type": "adaptive"}
            kwargs["output_config"] = {"effort": override.effort}
        return (_loopback_anthropic() if magpie else ChatAnthropic)(**kwargs)

    raise ModelConfigurationError(f"不支持的模型协议：{provider.protocol}")


def message_text(message: Any) -> str:
    """Normalize string and block-based model responses to plain text.

    注意：当 content 是多个 text block（如 OpenAI Responses API 流式输出）时，
    block 之间用换行符连接而不是空字符串，否则会丢失表格/列表等块边界的换行，
    导致前端 Markdown 无法解析表格和列表。
    """

    if message is None:
        return ""

    content = getattr(message, "content", message)
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return str(content or "")

    chunks: list[str] = []
    for block in content:
        if isinstance(block, str):
            chunks.append(block)
            continue
        if not isinstance(block, dict):
            continue
        block_type = block.get("type")
        if block_type not in {None, "text", "output_text"}:
            continue
        value = block.get("text") or block.get("content")
        if isinstance(value, str):
            chunks.append(value)

    # 用换行连接多个 block，保留块边界处的换行符。
    # 同时避免 block 之间相邻本就带换行时出现多余空行：先 strip 首尾空白，
    # 仅在非空块之间插入换行。
    non_empty = [c for c in chunks if c]
    return "\n".join(c.strip("\n") for c in non_empty)


def ensure_text_ai_message(message: Any) -> AIMessage:
    """Return an AIMessage whose content is safe for the existing app state."""

    content = message_text(message)
    if isinstance(message, AIMessage):
        try:
            message.content = content
            return message
        except Exception:
            pass
    return AIMessage(content=content)
