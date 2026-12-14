"""Synthetic evaluation transport only; never used by the live tutor.

Usage fields mirror provider-reported values (including Anthropic's uncached
input counter), not tokenizer estimates or billing. Missing values remain None.
"""

from __future__ import annotations

import asyncio
from contextlib import aclosing
from dataclasses import dataclass
import json
import re
from time import perf_counter
from typing import Any, AsyncIterator

import httpx
from langchain_core.messages import AIMessageChunk, HumanMessage, SystemMessage

from app.core.visible_reply import LeadingReasoningFilter, text_delta

MODEL = "workbuddy/deepseek-v4.1-flash"
_ORIGIN = "http://127.0.0.1:3425"
_APP_TAG = "magpie-interviewtutor"
_FIELDS = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
_FINISH_REASONS = {"end_turn", "max_tokens", "stop_sequence", "tool_use", "pause_turn", "refusal"}
_MAX_INPUT = 24_000
_MAX_OUTPUT = 8_000


class TransportFailure(RuntimeError):
    """Safe fixed failure code, with no provider or synthetic input text."""


def _blank_usage() -> dict:
    return dict.fromkeys(_FIELDS)


def _merge_usage(target: dict, usage: object) -> None:
    if isinstance(usage, dict):
        for key in _FIELDS:
            value = usage.get(key)
            if type(value) is int and value >= 0:
                target[key] = value


def _reason(value: object) -> str | None:
    return value if isinstance(value, str) and value in _FINISH_REASONS else None


@dataclass
class Observation:
    status: str
    total_ms: float
    first_visible_ms: float | None
    visible_text: str
    partial: bool
    final: dict | None
    usage: dict
    finish_reason: str | None
    provider_first_visible_ms: float | None = None
    provider_total_ms: float | None = None


async def observe_events(events, *, timeout_s: float = 45.0, clock=perf_counter, backend=None) -> Observation:
    """Gather either tutor events or AIMessageChunks. Never count partial as complete.

    Explicit cancellation events return a classified observation. Actual task cancellation
    propagates after closing its iterator; cancelling a benchmark must stop later calls.
    """
    if not (0 < timeout_s <= 45):
        raise ValueError("timeout must be within 45s")
    t0 = clock()
    tfirst = final = finish = None
    usage = _blank_usage()
    filt = LeadingReasoningFilter()
    parts: list[str] = []
    length = 0
    stream = aiter(events)

    async def consume():
        nonlocal tfirst, final, finish, length
        async for event in stream:
            raw = ""
            if isinstance(event, dict):
                kind = event.get("type")
                _merge_usage(usage, event.get("usage"))
                finish = _reason(event.get("finish_reason")) or finish
                if kind == "error":
                    return "provider_stream_error"
                if kind == "cancelled":
                    return "cancelled"
                if kind == "done":
                    final = event
                    return "received"
                if kind == "token":
                    raw = text_delta(event.get("content"))
            elif isinstance(event, AIMessageChunk):
                meta = event.response_metadata
                _merge_usage(usage, meta.get("eval_provider_usage"))
                lc_usage = event.usage_metadata
                if lc_usage and not meta.get("eval_provider_usage"):
                    _merge_usage(usage, lc_usage)
                    detail = lc_usage.get("input_token_details") or {}
                    _merge_usage(usage, {"cache_read_input_tokens": detail.get("cache_read"),
                                         "cache_creation_input_tokens": detail.get("cache_creation")})
                finish = _reason(meta.get("finish_reason")) or finish
                if meta.get("eval_terminal") is True:
                    return "received"
                raw = text_delta(event)
            if raw:
                visible = filt.feed(raw)
                length += len(visible)
                if length > _MAX_OUTPUT:
                    return "oversized_synthetic_answer"
                parts.append(visible)
                if tfirst is None and any(char.isalnum() for char in visible):
                    tfirst = round(1000 * (clock() - t0), 2)
        return "eof"

    start_state = getattr(backend, "call_epoch", None)
    try:
        if hasattr(stream, "aclose"):
            async with aclosing(stream):
                status = await asyncio.wait_for(consume(), timeout=timeout_s)
        else:
            status = await asyncio.wait_for(consume(), timeout=timeout_s)
    except asyncio.TimeoutError:
        status = "timeout"
    except TransportFailure as exc:
        status = str(exc)
    except httpx.HTTPError:
        status = "transport_error"
    # Retain usage from THIS call only. A zero-call exact or abstention turn must
    # not copy an earlier turn's receipt from the shared budget instance.
    provider_first = provider_total = None
    if backend is not None and getattr(backend, "call_epoch", None) != start_state:
        _merge_usage(usage, backend.last_usage)
        finish = _reason(backend.last_finish_reason) or finish
        provider_first = backend.last_first_visible_ms
        provider_total = backend.last_total_ms

    visible_text = "".join(parts)
    return Observation(status, round(1000 * (clock() - t0), 2), tfirst, visible_text,
                       bool(visible_text.strip()) and status != "received", final, usage, finish,
                       provider_first, provider_total)


_SOURCE = re.compile(r"(?m)^### \[(\d+)\] 面试题：")
_ANSWER = re.compile(r"(?ms)^专家回答：(.*?)(?=^差距分析：|^维度：|\Z)")


class _Backend:
    def astream(self, messages):
        return self.generate(messages)

    async def ainvoke(self, messages):
        overall = None
        async with aclosing(self.generate(messages)) as events:
            async for chunk in events:
                overall = chunk if overall is None else overall + chunk
        return overall if overall is not None else AIMessageChunk(content="")


class ReplayBackend(_Backend):
    """Deterministic extraction, not a simulated knowledgeable language model."""

    async def generate(self, messages) -> AsyncIterator[AIMessageChunk]:
        points = []
        for message in messages:
            if not isinstance(message, SystemMessage) or not isinstance(message.content, str):
                continue
            context = message.content[:_MAX_INPUT]
            headings = list(_SOURCE.finditer(context))
            for n, heading in enumerate(headings[:5]):
                end = headings[n + 1].start() if n + 1 < len(headings) else len(context)
                answer = _ANSWER.search(context, heading.end(), end)
                if answer:
                    line = next((line.strip() for line in answer[1].splitlines() if line.strip()), "")
                    if line:
                        points.append(f"{line[:300]} [{heading[1]}]")
        for i, text in enumerate(points or ["题库证据不足。"]):
            yield AIMessageChunk(content=("\n" if i else "") + text)
        yield AIMessageChunk(content="", response_metadata={"eval_terminal": True})


def _http_error(code: int) -> str:
    if code in (401, 403):
        return "account_or_authorization"
    if code in (402, 429):
        return "quota_or_rate_limit"
    if code == 404:
        return "endpoint_or_model_not_found"
    return "gateway_or_upstream_error" if code >= 500 else "protocol_http_error"


async def _sse(response):
    lines: list[str] = []
    size = 0
    async for line in response.aiter_lines():
        size += len(line)
        if size > 300_000:
            raise TransportFailure("oversized_synthetic_answer")
        if not line:
            if lines:
                try:
                    packet = json.loads("\n".join(lines))
                except (ValueError, RecursionError):
                    raise TransportFailure("malformed_stream") from None
                if not isinstance(packet, dict):
                    raise TransportFailure("malformed_stream")
                yield packet
                lines.clear()
        elif line.startswith("data:"):
            lines.append(line[5:].removeprefix(" "))
    # A partial SSE frame without delimiter is not a successful terminal frame.


def _payload(messages):
    system = []
    entries = []
    for message in messages:
        if not isinstance(message, (SystemMessage, HumanMessage)) or not isinstance(message.content, str):
            raise TransportFailure("synthetic_message_shape_invalid")
        if isinstance(message, SystemMessage):
            system.append(message.content)
        else:
            entries.append({"role": "user", "content": message.content})
    if len(entries) != 1 or len(system) > 1 or sum(map(len, system)) + len(entries[0]["content"]) > _MAX_INPUT:
        raise TransportFailure("synthetic_message_shape_invalid")
    return {"model": MODEL, "stream": True, "max_tokens": 512, "temperature": 0.3,
            "thinking": {"type": "disabled"}, "system": "\n".join(system), "messages": entries}


def _object(value):
    return value if isinstance(value, dict) else {}


class WorkBuddyBackend(_Backend):
    """Explicit two-opt-in, fixed loopback-only client; one shared budget across arms."""

    def __init__(self, *, allow_live: bool, synthetic_only: bool, max_requests: int = 12,
                 timeout_s: float = 42.0, transport=None):
        if allow_live is not True or synthetic_only is not True:
            raise ValueError("WorkBuddy requires two explicit synthetic-eval opt-ins")
        if type(max_requests) is not int or not (1 <= max_requests <= 12) or not (0 < timeout_s <= 45):
            raise ValueError("invalid evaluation request or time ceiling")
        self._transport = transport
        self._timeout = timeout_s
        self._cap = max_requests
        self._authorized_gateway = False
        self._stopped = None
        self._active = False
        self.request_count = 0
        self.call_epoch = 0
        self.last_usage = _blank_usage()
        self.last_finish_reason = None
        self.last_model = None
        self.last_first_visible_ms = self.last_total_ms = None

    async def _check_identity(self, client):
        hello = await client.get("/api/hello")
        if not hello.is_success or _object(hello.json()).get("name") != "magpie":
            raise TransportFailure("magpie_identity_unavailable")
        catalog = await client.get("/v1/models", headers={"authorization": f"Bearer {_APP_TAG}"})
        if not catalog.is_success:
            raise TransportFailure(_http_error(catalog.status_code))
        items = _object(catalog.json()).get("data")
        if not isinstance(items, list) or sum(
            _object(row).get("id") == MODEL and _object(row).get("owned_by") == "workbuddy" for row in items
        ) != 1:
            raise TransportFailure("exact_workbuddy_model_not_in_catalog")
        self._authorized_gateway = True

    async def generate(self, messages) -> AsyncIterator[AIMessageChunk]:
        if self._stopped:
            raise TransportFailure(self._stopped)
        if self._active:
            raise TransportFailure("parallel_requests_disabled")
        if self.request_count >= self._cap:
            raise TransportFailure("hard_request_ceiling")
        body = _payload(messages)
        self.call_epoch += 1
        self.last_usage, self.last_finish_reason, self.last_model = _blank_usage(), None, None
        self.last_first_visible_ms = self.last_total_ms = None
        self._active = True
        filt = LeadingReasoningFilter()
        t0 = perf_counter()
        posted = None
        completed = False

        async def within(awaitable):
            return await asyncio.wait_for(awaitable, timeout=max(0.0, self._timeout - (perf_counter() - t0)))
        try:
            async with httpx.AsyncClient(
                base_url=_ORIGIN, trust_env=False, follow_redirects=False,
                timeout=httpx.Timeout(self._timeout, connect=min(3.0, self._timeout)),
                transport=self._transport if self._transport is not None else httpx.AsyncHTTPTransport(
                    retries=0, trust_env=False,
                ),
            ) as client:
                if not self._authorized_gateway:
                    await within(self._check_identity(client))
                request = client.build_request("POST", "/v1/messages", json=body, headers={
                    "x-api-key": _APP_TAG, "anthropic-version": "2023-06-01", "accept": "text/event-stream",
                })
                if str(request.url) != _ORIGIN + "/v1/messages":
                    raise TransportFailure("unexpected_wire_destination")
                self.request_count += 1
                posted = perf_counter()
                response = await within(client.send(request, stream=True))
                try:
                    if not response.is_success:
                        raise TransportFailure(_http_error(response.status_code))
                    if response.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "text/event-stream":
                        raise TransportFailure("stream_protocol_unavailable")
                    header_model = response.headers.get("x-magpie-model")
                    seen = False
                    size = 0
                    async with aclosing(_sse(response)) as packets:
                        while True:
                            try:
                                packet = await within(anext(packets))
                            except StopAsyncIteration:
                                raise TransportFailure("eof") from None
                            kind = packet.get("type")
                            if kind == "error":
                                raise TransportFailure("provider_stream_error")
                            if kind == "message_start":
                                start = _object(packet.get("message"))
                                exact = {MODEL, MODEL.split("/", 1)[1]}
                                returned = start.get("model")
                                if seen or not isinstance(returned, str) or returned not in exact or (
                                    header_model is not None and header_model not in exact
                                ):
                                    raise TransportFailure("unexpected_returned_model")
                                self.last_model = MODEL
                                _merge_usage(self.last_usage, start.get("usage"))
                                seen = True
                            elif kind == "message_delta" and seen:
                                _merge_usage(self.last_usage, packet.get("usage"))
                                self.last_finish_reason = _reason(_object(packet.get("delta")).get("stop_reason"))
                            elif kind == "content_block_delta" and seen:
                                delta = _object(packet.get("delta"))
                                value = delta.get("text")
                                if delta.get("type") == "text_delta" and isinstance(value, str):
                                    size += len(value)
                                    if size > _MAX_OUTPUT:
                                        raise TransportFailure("oversized_synthetic_answer")
                                    visible = filt.feed(value)
                                    if visible:
                                        if self.last_first_visible_ms is None and any(c.isalnum() for c in visible):
                                            self.last_first_visible_ms = round(1000 * (perf_counter() - posted), 2)
                                        yield AIMessageChunk(content=visible)
                            elif kind == "message_stop":
                                if not seen:
                                    raise TransportFailure("unexpected_returned_model")
                                completed = True
                                self.last_total_ms = round(1000 * (perf_counter() - posted), 2)
                                yield AIMessageChunk(content="", response_metadata={
                                    "eval_terminal": True, "eval_provider_usage": dict(self.last_usage),
                                    "finish_reason": self.last_finish_reason,
                                })
                                return
                finally:
                    await response.aclose()
        except (asyncio.CancelledError, GeneratorExit):
            if not completed:
                self._stopped = "cancelled"
            raise
        except (httpx.TimeoutException, asyncio.TimeoutError):
            self._stopped = "timeout"
            raise TransportFailure(self._stopped) from None
        except httpx.HTTPError:
            self._stopped = "transport_error"
            raise TransportFailure(self._stopped) from None
        except (ValueError, RecursionError):
            self._stopped = "malformed_gateway_response"
            raise TransportFailure(self._stopped) from None
        except TransportFailure as exc:
            self._stopped = str(exc)
            raise
        finally:
            if posted is not None and self.last_total_ms is None:
                self.last_total_ms = round(1000 * (perf_counter() - posted), 2)
            self._active = False
