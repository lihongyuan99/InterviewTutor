"""Portfolio briefs and saved artifacts, no models or user material."""

from io import BytesIO
from xml.etree import ElementTree

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
import pytest

from app.api.portfolio import router
from app.core import memory
from app.portfolio import versions
from app.prep import diagrams, pack, store


@pytest.fixture
def scenario(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "workspace.sqlite3")
    monkeypatch.setattr(memory, "get_task", lambda goal: {"kind": "interview_goal"} if goal in {"a", "b"} else None)
    monkeypatch.setattr(pack, "_questions", lambda *_: [])
    app = FastAPI()
    app.include_router(router)
    data = BytesIO()
    Image.new("RGB", (40, 20), "white").save(data, "PNG")
    img = diagrams.add_image("a", "海量隐藏源数据.png", data.getvalue())
    card = diagrams.make_artifact("a", img["id"], diagrams.Observations(
        modules=[
            {"label": "队列 <script>alert(1)</script>", "evidence": "从左侧方框通往右侧方框"},
            {"label": "被省略的内部组件", "evidence": "未选中"},
        ],
        uncertainties=["未标注超时策略", "不应出现在一页纸的限制"],
    ))
    selection = {"card_id": card["id"], "title": "本地架构", "modules": [0], "uncertainties": [0]}
    return TestClient(app), img, selection


def test_explicit_preview_then_versioned_files_never_expose_unselected_material(scenario):
    client, _, choice = scenario
    root = "/goals/a/portfolio"
    assert client.get(root+"/sheets").json() == []
    preview = client.post(root+"/brief", json=choice).json()
    assert preview["brief"]["modules"][0]["label"].startswith("队列 <script>")
    assert "被省略" not in str(preview) and "海量隐藏" not in str(preview)
    assert client.get(root+"/sheets").json() == []
    proof = preview["approval"]
    assert client.post(root+"/sheets", json={**choice, "approval": proof, "reviewed": False}).status_code == 422
    assert client.post(root+"/sheets", json={**choice, "title":"未经确认的标题", "approval": proof, "reviewed": True}).status_code == 409
    assert client.post(root+"/sheets", json={**choice, "modules": [1], "approval": proof, "reviewed": True}).status_code == 409
    accepted = {**choice, "approval": proof, "reviewed": True}
    saved = client.post(root+"/sheets", json=accepted).raise_for_status().json()
    assert saved["version"] == 1
    assert client.post(root+"/sheets", json=accepted).json() == saved
    assert client.post(root+"/sheets", json={**accepted, "modules": [1]}).status_code == 409
    path = root + "/sheets/" + saved["id"]
    svg = client.get(path+"/file").raise_for_status()
    assert svg.headers["content-type"] == "image/svg+xml"
    assert svg.headers["cache-control"] == "no-store"
    assert "未标注超时策略" in svg.text and "不应出现在一页纸的限制" not in svg.text
    assert "<script>" not in svg.text and "&lt;script&gt;" in svg.text
    assert "被省略" not in svg.text and "http://www.w3.org/2000/svg" in svg.text
    tree = ElementTree.fromstring(svg.content)
    assert set(e.tag.rsplit("}", 1)[-1] for e in tree.iter()) <= {"svg", "title", "desc", "g", "rect", "text", "line"}
    assert not any("href" in a or a.startswith("on") for item in tree.iter() for a in item.attrib)
    page = client.get(path+"/file", params={"mode": "print"}).raise_for_status()
    assert page.headers["content-type"].startswith("text/html")
    assert "@page{size:A4 portrait" in page.text and svg.text in page.text
    assert client.get(path.replace("/a/", "/b/")+"/file").status_code == 404
    assert client.get(path+"/file", headers={"Origin": "https://untrusted.invalid"}).status_code == 403

    choice2 = {**choice, "title": "更换当前标题", "modules": [1]}
    preview2 = client.post(root+"/brief", json=choice2).raise_for_status().json()
    next_doc = client.post(root+"/sheets", json={**choice2, "approval": preview2["approval"], "reviewed": True}).raise_for_status().json()
    assert next_doc["version"] == 2 and next_doc["id"] != saved["id"]
    assert client.get(path+"/file").content == svg.content
    assert client.delete(path).status_code == 204 and client.get(path).status_code == 404
    assert [row["version"] for row in client.get(root+"/sheets").json()] == [2]


def test_selected_source_is_goal_scoped_and_deletion_before_approval_fails(scenario):
    client, image, spec = scenario
    root = "/goals/a/portfolio"
    assert client.post("/goals/b/portfolio/brief", json=spec).status_code == 404
    assert client.post(root+"/brief", json={**spec, "modules": [0, 0]}).status_code == 422
    assert client.post(root+"/brief", json={**spec, "modules": [9]}).status_code == 409
    result = client.post(root+"/brief", json=spec).raise_for_status().json()
    diagrams.remove_image("a", image["id"])
    attempt = client.post(root+"/sheets", json={**spec, "approval": result["approval"], "reviewed": True})
    assert attempt.status_code == 409 and client.get(root+"/sheets").json() == []


def test_expired_approval_cannot_create_artifact(scenario, monkeypatch):
    client, _, spec = scenario
    root = "/goals/a/portfolio"
    result = client.post(root+"/brief", json=spec).raise_for_status().json()
    monkeypatch.setattr(versions, "_TTL", 0)
    response = client.post(root+"/sheets", json={**spec, "reviewed": True, "approval": result["approval"]})
    assert response.status_code == 409 and client.get(root+"/sheets").json() == []
