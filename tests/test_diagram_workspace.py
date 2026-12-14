"""Safety and end-to-end contracts using only synthetic architecture images."""

import asyncio
import base64
from hashlib import sha256
from io import BytesIO
import json
from urllib.parse import quote

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
from PIL import Image, ImageDraw, PngImagePlugin
import pytest

from app.api.diagram_workspace import router
from app.core import memory
from app.prep import diagrams, pack, store


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "workspace.sqlite3")
    monkeypatch.setattr(memory, "get_task", lambda goal: {"kind": "interview_goal"} if goal in {"a", "b"} else None)
    monkeypatch.setattr(pack, "_questions", lambda goal, evidence: [{
        "question_id": "fixture-exact-id", "question": "题库中的真实配套题", "dimension": "design", "kind": "matched",
        "href": f"/goals/{goal}/practice?question_id=fixture-exact-id",
    }])
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def synthetic_image(fmt="PNG", *, metadata=True):
    image = Image.new("RGB", (360, 100), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((20, 20, 130, 75), outline="blue", width=2)
    draw.rectangle((225, 20, 345, 75), outline="blue", width=2)
    draw.text((45, 42), "CLIENT", fill="black")
    draw.text((245, 42), "API GATEWAY", fill="black")
    draw.line((131, 50, 224, 50), fill="navy", width=2)
    png = PngImagePlugin.PngInfo()
    png.add_text("synthetic-private-metadata", "not part of visible diagram")
    with BytesIO() as out:
        image.save(out, fmt, **({"pnginfo": png} if fmt == "PNG" and metadata else {}))
        return out.getvalue()


def upload(client, name="fixture.png", data=None, goal="a"):
    return client.post(f"/goals/{goal}/diagrams", headers={"X-Material-Filename": quote(name)},
                       content=synthetic_image() if data is None else data)


@pytest.mark.parametrize(("name", "fmt"), [("fixture.png", "PNG"), ("fixture.jpg", "JPEG"), ("fixture.webp", "WEBP")])
def test_upload_normalizes_allowed_types_without_metadata(client, name, fmt):
    raw = synthetic_image(fmt)
    response = upload(client, name, raw)
    assert response.status_code == 201
    item = response.json()
    assert item["observations"] is None
    pixels = client.get(f"/goals/a/diagrams/{item['id']}/image")
    assert pixels.headers["content-type"] == "image/png"
    assert pixels.headers["cache-control"] == "no-store"
    assert pixels.headers["x-content-type-options"] == "nosniff"
    assert sha256(pixels.content).hexdigest() == item["digest"]
    assert b"synthetic-private-metadata" not in pixels.content
    with Image.open(BytesIO(pixels.content)) as decoded:
        assert decoded.mode == "RGB" and decoded.size == (360, 100)


def test_rejects_svg_disguised_images_animation_and_oversized_streams(client, monkeypatch):
    assert upload(client, "test.svg", b"<svg/>").status_code == 422
    assert upload(client, "test.png", b"<svg/>").status_code == 422
    assert upload(client, "test.jpg", synthetic_image("PNG")).status_code == 422
    frames = [Image.new("RGB", (12, 12), c) for c in ("black", "white")]
    with BytesIO() as out:
        frames[0].save(out, "WEBP", save_all=True, append_images=frames[1:], duration=200)
        assert upload(client, "animated.webp", out.getvalue()).status_code == 422
    monkeypatch.setattr(diagrams, "MAX_PIXELS", 200)
    assert upload(client, "large.png").status_code == 413
    monkeypatch.setattr(diagrams, "MAX_INPUT", 22)
    assert client.post("/goals/a/diagrams", headers={"X-Material-Filename": "over.png"},
                       content=iter([b"a" * 12, b"b" * 12])).status_code == 413
    assert client.get("/goals/a/diagrams").json() == []


def test_consent_and_review_guardrails_with_cross_goal_isolation(client, monkeypatch):
    item = upload(client).json()
    key = item["id"]
    route = f"/goals/a/diagrams/{key}"
    initial = client.get(route).json()
    forwarded = []

    async def mock_analysis(mime, content):
        forwarded.append((mime, sha256(content).hexdigest()))
        return diagrams.Observations(modules=[
            {"label": "CLIENT", "evidence": "左侧方框"}, {"label": "API GATEWAY", "evidence": "右侧方框"},
        ], uncertainties=["箭头协议未标注"])

    monkeypatch.setattr(diagrams, "model_observations", mock_analysis)
    assert client.post(route + "/analyze", json={"approved_preview": initial["approval"]}).status_code == 422
    assert client.post(route + "/analyze", json={"consent": False, "approved_preview": initial["approval"]}).status_code == 422
    assert client.post(route + "/analyze", json={"consent": True, "approved_preview": "a" * 64}).status_code == 409
    assert client.get(f"/goals/b/diagrams/{key}/image").status_code == 404
    assert client.post(f"/goals/b/diagrams/{key}/analyze", json={
        "consent": True, "approved_preview": initial["approval"],
    }).status_code == 404
    assert client.get("/goals/a/diagrams", headers={"Origin": "https://external.invalid"}).status_code == 403
    assert not forwarded

    resp = client.post(route + "/analyze", json={"consent": True, "approved_preview": initial["approval"]})
    assert resp.status_code == 200 and len(resp.json()["modules"]) == 2
    assert forwarded == [("image/png", initial["digest"])]
    assert client.get(route).json()["observations"] == resp.json()
    confirmed = resp.json()
    confirmed["modules"][1]["label"] = "USER REVIEWED GATEWAY"
    assert client.post(route + "/cards", json={"observations": confirmed}).status_code == 422
    result = client.post(route + "/cards", json={"observations": confirmed, "reviewed": True})
    assert result.status_code == 201
    card = result.json()
    assert len(card["payload"]["questions"]) == 3
    assert "USER REVIEWED GATEWAY" in card["payload"]["questions"][1]["text"]
    assert "箭头协议未标注" in card["payload"]["questions"][2]["text"]
    assert all("href" not in q for q in card["payload"]["questions"])
    assert card["payload"]["related"][0]["href"].endswith("question_id=fixture-exact-id")
    assert forwarded == [("image/png", initial["digest"])]

    card_path = f'/goals/a/diagrams/cards/{card["id"]}'
    downloaded = client.get(card_path + "/markdown")
    assert downloaded.status_code == 200 and "USER REVIEWED GATEWAY" in downloaded.text
    assert "题库补充题（非以上原创题）" in downloaded.text
    assert client.get(card_path.replace("/goals/a/", "/goals/b/")).status_code == 404
    assert client.delete(route).json() == {"deleted": True, "deleted_artifacts": 1}
    assert client.get(card_path).status_code == 404


def test_vision_failure_preserves_image_and_manual_workflow(client, monkeypatch):
    key = upload(client).json()["id"]
    route = f"/goals/a/diagrams/{key}"
    info = client.get(route).json()

    async def failed(*_):
        raise store.PrepError("解析失败", 502)

    monkeypatch.setattr(diagrams, "model_observations", failed)
    assert client.post(route + "/analyze", json={"consent": True, "approved_preview": info["approval"]}).status_code == 502
    assert client.get(route).json()["observations"] is None
    assert client.get(route + "/image").status_code == 200
    artifact = client.post(route + "/cards", json={
        "reviewed": True, "observations": {"modules": [{"label": "CLIENT", "evidence": "左侧文字"}],
                                          "uncertainties": ["没有标出部署方式"]},
    })
    assert artifact.status_code == 201 and len(artifact.json()["payload"]["questions"]) == 3


def test_gateway_receives_only_normalized_image_and_fixed_prompt(monkeypatch):
    captured = []
    data = diagrams.normalize_image(synthetic_image(), "fixture.png")

    def handler(req):
        if req.url.path == "/api/hello":
            return httpx.Response(200, json={"name": "magpie"})
        if req.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": pack.MODEL, "owned_by": "workbuddy"}]})
        assert req.url.path == "/v1/messages"
        sent = json.loads(req.content)
        captured.append(sent)
        report = {"modules": [{"label": "CLIENT", "evidence": "左侧框"}], "uncertainties": []}
        return httpx.Response(200, json={"content": [{"type": "text", "text": json.dumps(report)}]})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(pack, "_profile", lambda: ("http://127.0.0.1:1", "fake-key"))
    monkeypatch.setattr(diagrams.httpx, "AsyncClient",
                        lambda **kw: real_client(**kw, transport=httpx.MockTransport(handler)))
    output = asyncio.run(diagrams.model_observations(data[0], data[3]))
    assert output.modules[0].label == "CLIENT"
    body, = captured
    assert body["model"] == pack.MODEL and "tools" not in body
    image = body["messages"][0]["content"][0]["source"]
    assert base64.b64decode(image["data"]) == data[3]
    assert all(key not in body for key in ("filename", "goal_id", "other_images"))
