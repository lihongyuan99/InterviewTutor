"""Check actual serialized wire bodies using a local-only synthetic HTTP transport."""
import asyncio
import json
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.messages import HumanMessage, SystemMessage

from app.api.settings import router
from app.core import context_budget, llm_factory, llm_settings, magpie_gateway, tutor_options
from app.core.llm_settings import LLMSettings, ModelEntry, ProviderConfig

FLASH = "workbuddy/deepseek-v4.1-flash"
PORT = 33425


def fixture_provider(protocol="anthropic", **overrides):
    return ProviderConfig(**{
        "id": "magpie-fixture", "name": "Magpie fixture", "protocol": protocol,
        "api_key": "", "api_base_url": "", "temperature": None, "max_tokens": None,
        "models": [ModelEntry(id=FLASH, name="Flash")], "active_model": FLASH, **overrides,
    })


@pytest.fixture
def wire(monkeypatch):
    bodies, requests = [], []

    def handler(request):
        requests.append(request)
        assert request.url.host == "127.0.0.1"
        if request.url.path == "/v1/messages":
            bodies.append(json.loads(request.content))
            return httpx.Response(200, json={
                "id": "msg_fake", "type": "message", "role": "assistant", "model": FLASH,
                "content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn",
                "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1},
            })
        if request.url.path == "/v1/chat/completions":
            bodies.append(json.loads(request.content))
            return httpx.Response(200, json={
                "id": "fake", "object": "chat.completion", "created": 123, "model": FLASH,
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            })
        if request.url.path == "/v1/responses":
            bodies.append(json.loads(request.content))
            return httpx.Response(400, json={"error": {"message": "Captured synthetic fixture"}})
        raise AssertionError(f"Unexpected route {request.url.path}")

    transport = httpx.MockTransport(handler)
    sync = httpx.Client(transport=transport, trust_env=False)
    asynchronous = httpx.AsyncClient(transport=transport, trust_env=False)

    def client_pair(base_url, *, trust_env):
        assert not trust_env
        assert base_url in {f"http://127.0.0.1:{PORT}", f"http://127.0.0.1:{PORT}/v1"}
        return sync, asynchronous

    monkeypatch.setattr(llm_factory, "_get_http_clients", client_pair)
    monkeypatch.setattr(magpie_gateway, "local_port", lambda: PORT)
    monkeypatch.setattr(llm_factory, "verify_local", lambda origin: assert_local(origin))
    yield bodies, requests
    sync.close()
    asyncio.run(asynchronous.aclose())


def assert_local(origin):
    assert origin == f"http://127.0.0.1:{PORT}"


def set_active(monkeypatch, provider):
    config = LLMSettings(active_provider_id=provider.id, providers=[provider])
    for module in (llm_factory, tutor_options, context_budget):
        monkeypatch.setattr(module, "load_llm_settings", lambda: config)


@pytest.mark.parametrize("temperature", [None, 0.0, 0.8])
def test_anthropic_wire_omits_temperature_only_when_inherited_and_never_zero_length(monkeypatch, wire, temperature):
    p = fixture_provider(temperature=temperature)
    set_active(monkeypatch, p)
    m = llm_factory.create_chat_model(temperature=0.2 if temperature is None else None)
    assert asyncio.run(m.ainvoke([SystemMessage(content="fixture"), HumanMessage(content="hi")])).content == "ok"
    body, req = wire[0][0], wire[1][0]
    assert body["model"] == FLASH
    assert req.url.path == "/v1/messages" and req.headers["x-api-key"] == magpie_gateway.APP_TAG_KEY
    assert body["max_tokens"] == 2000
    if temperature is None:
        assert "temperature" not in body
    else:
        assert body["temperature"] == temperature


@pytest.mark.parametrize("protocol,path", [
    ("openai_compatible", "/v1/chat/completions"),
    ("openai_responses", "/v1/responses"),
])
def test_openai_wire_does_not_inject_temperature_or_maximum(monkeypatch, wire, protocol, path):
    set_active(monkeypatch, fixture_provider(protocol))
    m = llm_factory.create_chat_model(temperature=0.2)
    if protocol == "openai_responses":
        from openai import BadRequestError
        with pytest.raises(BadRequestError):
            m.invoke([HumanMessage(content="hi")])
    else:
        assert m.invoke([HumanMessage(content="hi")]).content == "ok"
    body, req = wire[0][0], wire[1][0]
    assert req.url.path == path and req.headers["authorization"] == f"Bearer {magpie_gateway.APP_TAG_KEY}"
    assert not {"temperature", "max_tokens", "max_completion_tokens", "max_output_tokens"} & body.keys()


def test_blank_does_not_remove_scoring_deep_search_or_reasoning_budgets(monkeypatch, wire):
    p = fixture_provider(api_base_url=f"http://127.0.0.1:{PORT}/v1/messages")
    set_active(monkeypatch, p)
    for opt, wanted in (({"role": "judge"}, 512), ({"max_tokens": 1150, "role": "tutor"}, 1150)):
        model = llm_factory.create_chat_model(**opt)
        payload = model._get_request_payload([HumanMessage(content="hi")])
        assert payload["max_tokens"] == wanted
        assert "temperature" not in payload
    token = tutor_options.tutor_invocation.set(tutor_options.TutorInvocation(p, "max", 16384))
    try:
        payload = llm_factory.create_chat_model(role="tutor", streaming=True)._get_request_payload([HumanMessage(content="hi")])
        assert payload["max_tokens"] == 4096 and payload["output_config"] == {"effort": "max"}
        assert "temperature" not in payload
        assert context_budget.input_budget("tutor", visible=True) == 16384 - 1638 - 4096
        assert context_budget.input_budget("tutor") == 8192 - 819 - 2000
    finally:
        tutor_options.tutor_invocation.reset(token)


def test_local_only_port_normalization_and_app_tag_never_go_to_unverified_service(monkeypatch, tmp_path):
    conf = tmp_path / "settings.json"
    monkeypatch.setattr(magpie_gateway, "settings_path", lambda: conf)
    assert magpie_gateway.local_origin("") == "http://127.0.0.1:3425"
    conf.write_text(json.dumps({"port": PORT, "another_field": "irrelevant"}))
    assert magpie_gateway.local_origin("") == f"http://127.0.0.1:{PORT}"
    assert magpie_gateway.local_origin(f"http://localhost:{PORT}/v1/messages") == f"http://127.0.0.1:{PORT}"
    for bad in (
        "https://example.com/v1", f"http://127.0.0.1:{PORT}/v1/messages?a=b",
        f"http://user@127.0.0.1:{PORT}", f"http://127.0.0.1:{PORT}/non-magpie",
    ):
        with pytest.raises(ValueError, match="本机"):
            magpie_gateway.local_origin(bad)
    set_active(monkeypatch, fixture_provider(api_key="SYNTHETIC-KEEP-LOCAL"))

    class WrongService:
        def __init__(self, **opts):
            assert opts["trust_env"] is False and opts["follow_redirects"] is False
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def get(self, path):
            assert path == "/api/hello"
            return httpx.Response(200, json={"name": "wrong"}, request=httpx.Request("GET", "http://127.0.0.1"))
    monkeypatch.setattr(magpie_gateway.httpx, "Client", WrongService)
    with pytest.raises(llm_factory.ModelConfigurationError, match="未找到已验证的本机 Magpie"):
        llm_factory.create_chat_model()
    assert json.loads(conf.read_text()) == {"port": PORT, "another_field": "irrelevant"}


def test_only_explicit_null_clears_saved_values_and_advances_no_other_provider(tmp_path, monkeypatch):
    target = tmp_path / "isolated.json"
    monkeypatch.setattr(llm_settings, "SETTINGS_PATH", target)
    old = fixture_provider(temperature=0.0, max_tokens=4096, api_base_url=f"http://127.0.0.1:{PORT}",
                           api_key="synthetic")
    cloud = ProviderConfig(id="cloud", name="Cloud", models=[ModelEntry(id="m", name="M")],
                           api_key="synthetic-other", temperature=.8, max_tokens=1234)
    llm_settings.save_llm_settings(LLMSettings(active_provider_id=old.id, providers=[old, cloud]))
    baseline = target.read_bytes()
    app = FastAPI()
    app.include_router(router)
    c = TestClient(app)
    posted = c.get("/settings/llm").json()
    assert posted["magpie_defaults_supported"] is True
    assert posted["providers"][0]["temperature"] == 0.0 and posted["providers"][0]["max_tokens"] == 4096
    assert target.read_bytes() == baseline
    for field in ("api_base_url", "temperature", "max_tokens"):
        del posted["providers"][0][field]
    c.put("/settings/llm", json=posted).raise_for_status()
    actual = llm_settings.load_llm_settings()
    assert actual.providers[0].temperature == 0.0 and actual.providers[0].max_tokens == 4096
    posted["providers"][0].update(api_base_url="", temperature=None, max_tokens=None)
    c.put("/settings/llm", json=posted).raise_for_status()
    actual = llm_settings.load_llm_settings()
    assert actual.providers[0].api_key == "synthetic" and actual.providers[0].active_model == FLASH
    assert actual.providers[0].api_base_url == "" and actual.providers[0].temperature is None
    assert actual.providers[0].max_tokens is None
    assert actual.providers[1].temperature == .8 and actual.providers[1].max_tokens == 1234
    posted["providers"][0]["max_tokens"] = 0
    assert c.put("/settings/llm", json=posted).status_code == 422
    assert llm_settings.load_llm_settings().providers[0].max_tokens is None
