"""Per-reply latency and aggregate LLM token accounting."""

from __future__ import annotations

import threading
import time
from collections.abc import Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Literal
from unicodedata import category

from langchain_core.callbacks import BaseCallbackHandler
from pydantic import BaseModel, Field


VisibleMode = Literal["model_stream", "buffered"]


class FirstVisible:
    """Server time to a substantive answer delta, not transport/browser TTFT."""

    def __init__(self):
        self.at: float | None = None
        self.mode: VisibleMode | None = None

    def observe(self, text: str, mode: VisibleMode) -> None:
        if self.at is None and any(c.isalnum() or category(c) == "So" for c in text):
            self.at, self.mode = time.perf_counter(), mode


class ReplyMetrics(BaseModel):
    """Metrics shown alongside one assistant reply."""

    elapsed_ms: int = Field(default=0, ge=0)
    first_visible_ms: int | None = Field(default=None, ge=0)
    first_visible_mode: VisibleMode | None = None
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    total_tokens: int | None = Field(default=None, ge=0)
    cache_read_input_tokens: int | None = Field(default=None, ge=0)
    cache_write_input_tokens: int | None = Field(default=None, ge=0)
    other_input_tokens: int | None = Field(default=None, ge=0)
    usage_reported_calls: int | None = Field(default=None, ge=0)
    llm_calls: int = Field(default=0, ge=0)


def _as_mapping(value: Any) -> Mapping[str, Any] | None:
    if isinstance(value, Mapping):
        return value
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        dumped = model_dump()
        if isinstance(dumped, Mapping):
            return dumped
    return None


_FIELDS = ("input_tokens", "output_tokens", "total_tokens", "cache_read_input_tokens", "cache_write_input_tokens", "other_input_tokens")
Usage = tuple[int | None, ...]


def _token_count(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _normalize_usage(value: Any) -> Usage | None:
    usage = _as_mapping(value)
    if not usage:
        return None
    for nested_key in ("usage_metadata", "token_usage", "usage"):
        nested = _as_mapping(usage.get(nested_key))
        if nested:
            usage = nested
            break
    inp = _token_count(usage.get("input_tokens", usage.get("prompt_tokens")))
    out = _token_count(usage.get("output_tokens", usage.get("completion_tokens")))
    total = _token_count(usage.get("total_tokens"))
    details = _as_mapping(usage.get("input_token_details")) or {}
    raw_details = _as_mapping(usage.get("prompt_tokens_details") or usage.get("input_tokens_details")) or {}
    read = _token_count(details.get("cache_read", raw_details.get("cached_tokens")))
    write = _token_count(details.get("cache_creation", raw_details.get("cache_creation_tokens")))
    ttl_writes = [_token_count(details.get(key)) for key in ("ephemeral_5m_input_tokens", "ephemeral_1h_input_tokens")]
    if any(item is not None for item in ttl_writes):
        write = sum(item for item in ttl_writes if item is not None)
    other = None
    if "cache_read_input_tokens" in usage or "cache_creation_input_tokens" in usage:
        # Raw Anthropic excludes both cache categories from input_tokens.
        read = _token_count(usage.get("cache_read_input_tokens"))
        write = _token_count(usage.get("cache_creation_input_tokens"))
        raw_ttl = _as_mapping(usage.get("cache_creation")) or {}
        if write is None:
            components = [_token_count(raw_ttl.get(key)) for key in ("ephemeral_5m_input_tokens", "ephemeral_1h_input_tokens")]
            if all(value is not None for value in components):
                write = sum(components)
        other = inp
        inp = inp + read + write if None not in (inp, read, write) else None
    elif None not in (inp, read, write) and read + write <= inp:
        other = inp - read - write
    if total is None and inp is not None and out is not None:
        total = inp + out
    return (inp, out, total, read, write, other) if any(x is not None for x in (inp, out, total, read, write, other)) else None


def _usage_from_value(
    value: Any,
    visited: set[int] | None = None,
) -> Usage | None:
    """Find usage in callback results or ``astream_events`` payloads."""
    if value is None:
        return None

    if visited is None:
        visited = set()
    marker = id(value)
    if marker in visited:
        return None
    visited.add(marker)

    usage = _normalize_usage(value)
    if usage is not None:
        return usage

    for attribute in (
        "usage_metadata",
        "response_metadata",
        "generation_info",
        "llm_output",
        "message",
        "generations",
    ):
        usage = _usage_from_value(getattr(value, attribute, None), visited)
        if usage is not None:
            return usage

    mapping = _as_mapping(value)
    if mapping is not None:
        for key in (
            "output",
            "message",
            "chunk",
            "response",
            "result",
            "generations",
            "llm_output",
        ):
            usage = _usage_from_value(mapping.get(key), visited)
            if usage is not None:
                return usage

    if isinstance(value, (list, tuple)):
        for item in value:
            usage = _usage_from_value(item, visited)
            if usage is not None:
                return usage

    return None


class ReplyMetricsCallback(BaseCallbackHandler):
    """Aggregate usage from every LLM run belonging to one user request."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._usage_by_run: dict[str, Usage] = {}

    def on_llm_start(self, serialized, prompts, *, run_id: Any, **kwargs: Any) -> None:
        self.record_llm_end(None, run_id=run_id)

    def on_chat_model_start(self, serialized, messages, *, run_id: Any, **kwargs: Any) -> None:
        self.record_llm_end(None, run_id=run_id)

    def on_llm_end(self, response: Any, *, run_id: Any, **kwargs: Any) -> None:
        self.record_llm_end(response, run_id=run_id)

    def on_llm_error(self, error: BaseException, *, run_id: Any, **kwargs: Any) -> None:
        self.record_llm_end(kwargs.get("response"), run_id=run_id)

    def record_llm_end(self, response: Any, *, run_id: Any) -> None:
        """Deduplicate callback and graph event payloads for each observed run."""
        key = str(run_id) if run_id is not None else f"anonymous:{id(response)}"
        usage = _usage_from_value(response) or (None,) * len(_FIELDS)
        with self._lock:
            previous = self._usage_by_run.get(key, (None,) * len(_FIELDS))
            self._usage_by_run[key] = tuple(
                max(a, b) if a is not None and b is not None else a if b is None else b
                for a, b in zip(previous, usage)
            )

    def snapshot(self, started_at: float, visible: FirstVisible | None = None) -> ReplyMetrics:
        elapsed_ms = max(0, round((time.perf_counter() - started_at) * 1000))
        with self._lock:
            rows = list(self._usage_by_run.values())
            totals = {}
            for i, key in enumerate(_FIELDS):
                values = [row[i] for row in rows]
                totals[key] = sum(values) if None not in values else None
            return ReplyMetrics(
                elapsed_ms=elapsed_ms, llm_calls=len(rows),
                first_visible_ms=(max(0, round((visible.at - started_at) * 1000))
                                  if visible and visible.at is not None else None),
                first_visible_mode=visible.mode if visible else None,
                usage_reported_calls=sum(all(v is not None for v in row[:3]) for row in rows),
                **totals,
            )


_active_callback: ContextVar[ReplyMetricsCallback | None] = ContextVar(
    "active_reply_metrics_callback",
    default=None,
)


def get_active_reply_metrics_callback() -> ReplyMetricsCallback | None:
    """Return the metrics collector bound to the current request context."""
    return _active_callback.get()


def activate_reply_metrics_callback(callback: ReplyMetricsCallback | None):
    """Bind a collector and return the token needed to restore the context."""
    return _active_callback.set(callback)


def reset_reply_metrics_callback(token: Any) -> None:
    """Restore the request context returned by ``activate_reply_metrics_callback``."""
    _active_callback.reset(token)


@contextmanager
def bind_reply_metrics_callback(callback: ReplyMetricsCallback):
    """Expose a collector to models created by nested graph functions."""
    token = activate_reply_metrics_callback(callback)
    try:
        yield
    finally:
        reset_reply_metrics_callback(token)
