"""No real gateway, models or user sessions are used by these tests."""

import io
import json
import wave

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import history, speech


def _wav():
    target = io.BytesIO()
    with wave.open(target, "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", ""))
        audio.writeframes(b"\x00\x01" * 100)
    return target.getvalue()


ANSWER = "**向量检索**\n[说明](https://example.org/private)\n```python\nprint('hidden')\n```"
REQUEST = {"task_id": "goal", "session_id": "s-1", "speech_id": speech.speech_id(ANSWER)}


@pytest.fixture()
def api(monkeypatch):
    items = [
        ("user", "不要朗读我的提问"),
        ("assistant", ANSWER),
        ("assistant", "另一条新回复"),
        ("assistant", "长" * 2001),
        ("assistant", "```code```"),
    ]
    recorded = {
        "session_id": "s-1", "task_id": "goal", "topic": "测试", "last_updated": "",
        "messages": [{"role": role, "content": text, "message_id": str(i), "timestamp": ""}
                     for i, (role, text) in enumerate(items)],
    }
    monkeypatch.setattr(speech.memory, "get_session_messages", lambda _: recorded)
    calls = []
    replies = [httpx.Response(200, json={"name": "magpie"}), httpx.Response(200, content=_wav())]

    def request(req):
        calls.append(req)
        res = replies.pop(0)
        if isinstance(res, Exception):
            raise res
        return res

    http_client = httpx.AsyncClient

    def local_only(**kwargs):
        assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        return http_client(transport=httpx.MockTransport(request), **kwargs)

    app = FastAPI()
    app.include_router(speech.router)
    app.include_router(history.router, prefix="/history")
    with TestClient(app, base_url="http://127.0.0.1:8001") as client:
        monkeypatch.setattr(httpx, "AsyncClient", local_only)
        yield client, calls, replies


def test_only_clicked_assistant_body_goes_to_fixed_service(api):
    client, calls, _ = api
    messages = client.get("/history/sessions/s-1/messages").json()["messages"]
    assert not messages[0].get("speech_id") and messages[1]["speech_id"] == REQUEST["speech_id"]
    assert not calls
    response = client.post("/chat/speech", json=REQUEST, headers={"Origin": "http://localhost:5173"})
    assert response.status_code == 200 and response.content == _wav()
    assert response.headers["content-type"] == "audio/wav" and response.headers["cache-control"] == "no-store"
    assert [r.url.path for r in calls] == ["/api/hello", "/v1/audio/speech"]
    assert all(r.url.host == "127.0.0.1" for r in calls)
    assert json.loads(calls[1].content) == {
        "model": "workbuddy/workbuddy-tts", "input": "向量检索\n说明", "response_format": "wav",
    }


@pytest.mark.parametrize("fields,expected", [
    ({"speech_id": speech.speech_id("不要朗读我的提问")}, 404),
    ({"task_id": "other"}, 404),
    ({"session_id": "other"}, 404),
    ({"session_id": "../s-1"}, 422),
    ({"model": "other", "input": "自定义文本"}, 422),
    ({"speech_id": speech.speech_id("长" * 2001)}, 413),
    ({"speech_id": speech.speech_id("```code```")}, 422),
])
def test_invalid_or_private_requests_never_touch_gateway(api, fields, expected):
    client, calls, _ = api
    assert client.post("/chat/speech", json={**REQUEST, **fields}).status_code == expected
    assert not calls


def test_external_site_cannot_trigger_speech(api):
    client, calls, _ = api
    response = client.post("/chat/speech", json=REQUEST, headers={"Origin": "https://localhost.invalid"})
    assert response.status_code == 403 and not calls


@pytest.mark.parametrize("bad,expected", [
    (httpx.Response(403, text="secret-token"), 503),
    (httpx.Response(200, content=b"not a wave"), 503),
    (httpx.Response(200, content=_wav()[:-1]), 503),
    (httpx.Response(200, content=_wav(), headers={"x-magpie-model": "other"}), 503),
    (httpx.ReadTimeout("secret-token"), 504),
])
def test_synthesis_failure_does_not_leak_or_fallback(api, bad, expected):
    client, calls, replies = api
    replies[1] = bad
    response = client.post("/chat/speech", json=REQUEST)
    assert response.status_code == expected and len(calls) == 2
    assert "secret-token" not in response.text and "向量检索" not in response.text


def test_different_local_service_never_receives_answer(api):
    client, calls, replies = api
    replies[0] = httpx.Response(200, json={"name": "not-magpie"})
    assert client.post("/chat/speech", json=REQUEST).status_code == 503
    assert len(calls) == 1 and calls[0].method == "GET"


def recording(samples=16000):
    target = io.BytesIO()
    with wave.open(target, "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", ""))
        audio.writeframes(b"\x00\x01" * samples)
    return target.getvalue()


def transcribe(client, data, mime="audio/wav", origin="http://localhost:5173"):
    return client.post("/chat/transcribe", content=data, headers={"Content-Type": mime, "Origin": origin})


def test_transcribe_returns_text_only_to_editor_and_only_for_workbuddy(api):
    client, calls, replies = api
    replies[1] = httpx.Response(200, json={"text": "  什么是向量检索？  "})
    wav = recording()
    result = transcribe(client, wav)
    assert result.status_code == 200 and result.json() == {"text": "什么是向量检索？"}
    assert result.headers["cache-control"] == "no-store"
    assert len(calls) == 2 and calls[1].url.path == "/v1/audio/transcriptions"
    assert calls[1].url.host == "127.0.0.1"
    body = calls[1].content
    assert b'workbuddy/workbuddy-transcribe' in body and b'name="file"' in body and wav in body
    assert b"task_id" not in body and b"session_id" not in body


@pytest.mark.parametrize("data,mime,expected", [
    (recording(), "audio/webm", 415),
    (b"not a WAV", "audio/wav", 422),
    (recording(1000), "audio/wav", 422),
    (recording() + b"extra", "audio/wav", 422),
    (recording(480001), "audio/wav", 413),
])
def test_transcription_strict_limits(api, data, mime, expected):
    client, calls, _ = api
    assert transcribe(client, data, mime).status_code == expected
    assert not calls


def test_transcription_rejects_unrelated_sites(api):
    client, calls, _ = api
    assert transcribe(client, recording(), origin="https://attacker.invalid").status_code == 403
    assert not calls


@pytest.mark.parametrize("reply,status", [
    (httpx.Response(200, json={"text": "  "}), 422),
    (httpx.Response(200, json={"result": "secret"}), 503),
    (httpx.Response(403, text="hidden"), 503),
    (httpx.ReadTimeout("secret"), 504),
])
def test_bad_transcription_does_not_leak_or_retry(api, reply, status):
    client, calls, replies = api
    replies[1] = reply
    response = transcribe(client, recording())
    assert response.status_code == status and len(calls) == 2
    assert "secret" not in response.text and "hidden" not in response.text
