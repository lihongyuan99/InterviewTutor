"""The menu sends only validated, request-bound choices; no gateway in these tests."""
import asyncio
import json
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from langchain_core.messages import AIMessageChunk, HumanMessage

from app.api import chat
from app.core import agent_builder, context_budget, llm_factory, memory, tutor_options as opts
from app.core.llm_settings import LLMSettings, ModelEntry, ProviderConfig

FLASH = "workbuddy/deepseek-v4.1-flash"
OTHER = "workbuddy/other"


@pytest.fixture
def catalog(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    p = ProviderConfig(
        id="magpie-test", name="Magpie", protocol="anthropic", api_key="DUMMY-TEST-ONLY",
        api_base_url="http://127.0.0.1:3425", active_model=FLASH, max_tokens=4096,
        models=[ModelEntry(id=x, name=x.upper()) for x in [FLASH, OTHER, "auto/flash", "workbuddy/not-enabled"]],
    )
    settings = LLMSettings(active_provider_id=p.id, providers=[p])
    calls = []

    async def fake_catalog(provider):
        calls.append(provider.id)
        return {
            FLASH: {"owned_by": "workbuddy", "context_window": 10**6, "max_output_tokens": 128000,
                    "reasoning_levels": ["none", "low", "high", "max"]},
            OTHER: {"owned_by": "workbuddy", "context_window": 16000},
        }

    monkeypatch.setattr(opts, "load_llm_settings", lambda: settings)
    monkeypatch.setattr(opts, "_catalog_models", fake_catalog)
    monkeypatch.setattr(llm_factory, "load_llm_settings", lambda: settings)
    monkeypatch.setattr(llm_factory, "verify_local", lambda _: None)
    monkeypatch.setattr(context_budget, "load_llm_settings", lambda: settings)
    monkeypatch.setattr(memory, "maybe_auto_title_task", lambda *_: None)
    monkeypatch.setattr(chat.settings, "RAG_ENABLED", False)
    monkeypatch.setattr(memory, "run_session_maintenance", lambda **kw: None)
    return settings, calls


def test_catalog_limits_are_not_project_processing_or_secrets(catalog):
    response = asyncio.run(opts.tutor_catalog())
    assert response.default_window == 8192
    assert response.models[0].provider_context == 1000000
    assert response.models[0].context_windows == [16384, 32768]
    assert response.models[0].effort_levels == ["none", "low", "high", "max"]
    assert [m.id for m in response.models] == [FLASH, OTHER]
    assert "3425" not in response.model_dump_json() and "DUMMY" not in response.model_dump_json()


@pytest.mark.parametrize("body", [
    {"model_id": "auto/flash"},
    {"model_id": "workbuddy/not-enabled"},
    {"model_id": OTHER, "effort": "max"},
    {"context_window": 1000000},
    {"context_window": 777},
    {"revision": "0" * 32},
])
def test_rejects_unavailable_choices(body, catalog):
    current = asyncio.run(opts.tutor_catalog())
    with pytest.raises(ValueError):
        asyncio.run(opts.validate_tutor_options(opts.TutorOptions(
            **{"revision": current.revision, "model_id": FLASH, **body}
        )))


def test_options_only_change_visible_transport_and_real_budget(catalog):
    current = asyncio.run(opts.tutor_catalog())
    selected = asyncio.run(opts.validate_tutor_options(opts.TutorOptions(
        revision=current.revision, model_id=FLASH, effort="max", context_window=32768,
    )))
    token = opts.tutor_invocation.set(selected)
    try:
        reply = llm_factory.create_chat_model(role="tutor", streaming=True)
        payload = reply._get_request_payload([HumanMessage(content="测试")])
        assert payload["model"] == FLASH and payload["max_tokens"] == 4096
        assert payload["thinking"] == {"type": "adaptive"}
        assert payload["output_config"] == {"effort": "max"}
        assert context_budget.input_budget("tutor", visible=True) == 32768 - 3276 - 4096
        assert context_budget.input_budget("tutor") == 8192 - 819 - 2000
        router = llm_factory.create_chat_model(role="router")._get_request_payload([HumanMessage(content="测试")])
        assert router["max_tokens"] == 256
        assert "thinking" not in router and "output_config" not in router
    finally:
        opts.tutor_invocation.reset(token)
    assert opts.visible_invocation("tutor") is None


def test_visible_reply_scope_is_concurrent_and_drops_thinking_from_wire_and_history(catalog, monkeypatch):
    seen = []

    class Fake:
        async def astream(self, inputs, config=None):
            policy = opts.tutor_invocation.get()
            seen.append((policy.provider.active_model, policy.effort) if policy else None)
            await asyncio.sleep(.05)
            yield AIMessageChunk(content=[{"type": "thinking", "text": "hidden-block"}],
                                 additional_kwargs={"reasoning_content": "hidden-metadata"})
            yield AIMessageChunk(content=[{"type": "text", "text": "可见回答"}])

    monkeypatch.setattr(agent_builder, "create_chat_model", lambda **kw: Fake())
    app = FastAPI()
    app.include_router(chat.router)

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as c:
            revision = (await c.get("/chat/options")).json()["revision"]
            def body(s, model, effort):
                return {"session_id": s, "message": "什么是向量检索？",
                        "tutor_options": {"revision": revision, "model_id": model, "effort": effort}}
            yes, other = await asyncio.gather(
                c.post("/chat/stream", json=body("s1", FLASH, "none")),
                c.post("/chat", json=body("s2", OTHER, None)),
            )
            assert yes.status_code == other.status_code == 200
            assert "可见回答" in yes.text and other.json()["reply"] == "可见回答"
            assert "hidden-block" not in yes.text and "hidden-metadata" not in yes.text
            bad = await c.post("/chat/stream", json=body("s3", OTHER, "max"))
            assert bad.status_code == 409
            neutral = await c.post("/chat", json={"session_id": "s4", "message": "什么是缓存？"})
            assert neutral.status_code == 200
            assert not Path(memory._get_session_path("s3")).exists()
        assert (FLASH, "none") in seen and (OTHER, None) in seen and seen.count(None) == 1
        assert "hidden-" not in Path(memory._get_session_path("s1")).read_text()
        assert "hidden-" not in Path(memory._get_session_path("s2")).read_text()
    asyncio.run(run())
