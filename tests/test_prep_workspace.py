"""Prep workspaces operate on synthetic materials and a tiny fixture question bank."""

from contextlib import closing
from io import BytesIO
import sqlite3
from types import SimpleNamespace
from urllib.parse import quote
from zipfile import ZipFile

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.prep_workspace import router
from app.core import memory
from app.prep import documents, pack, store


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "workspace.sqlite3")
    monkeypatch.setattr(memory, "get_task", lambda goal: {"kind": "interview_goal"} if goal in {"one", "two"} else None)
    path = tmp_path / "catalog.sqlite3"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE knowledge (id, question, dimension, tags)")
        db.executemany("INSERT INTO knowledge VALUES (?, ?, ?, ?)", [
            ("python-1", "说明 Python 并发的取舍", "engineering", '["Python"]'),
            ("react-1", "React 状态如何更新？", "engineering", '["React"]'),
            ("docker-1", "Docker 镜像如何瘦身？", "deployment", '["Docker"]'),
            ("more-1", "怎样解释项目中的个人贡献？", "hr", '[]'),
        ])
    monkeypatch.setattr(pack.snapshot_manager, "resolve", lambda: SimpleNamespace(db_path=path))
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def _upload(client, name="简历.md", content=None, goal="one", kind="resume"):
    body = content or "# 案例\n- Python 实现了可重放的采集服务，产生 18 项合成测量。\n- 邮箱：candidate@example.test"
    return client.post(f"/goals/{goal}/prep/materials/upload?kind={kind}", content=body,
                       headers={"X-Material-Filename": quote(name)})


def _prepare(client):
    resume = _upload(client)
    assert resume.status_code == 201
    jd = client.post("/goals/one/prep/materials/paste", json={
        "text": "# 岗位要求\n- 熟悉 Python 与代理服务，具有独立交付经验。\n- 熟悉 React 前端及状态管理。\n- 掌握 Docker 镜像部署和回滚。"
    })
    assert jd.status_code == 201
    return {"resume_id": resume.json()["id"], "jd_id": jd.json()["id"]}


def test_local_evidence_scope_citations_versioning_and_deletion(client, monkeypatch):
    async def no_network(_):
        pytest.fail("Local actions must not send materials to a model")

    monkeypatch.setattr(pack, "model_actions", no_network)
    selected = _prepare(client)
    result = client.post("/goals/one/prep/packs", json=selected)
    assert result.status_code == 201
    item = result.json()
    assert item["version"] == 1 and item["mode"] == "local"
    payload = item["payload"]
    assert payload["evidence"][0]["evidence"]["location"].startswith("案例")
    assert "独立交付" in payload["evidence"][0]["requirement"]["text"]
    assert {r["keywords"][0] for r in payload["evidence"] if not r["evidence"]} == {"React", "Docker"}
    assert {q["question_id"] for q in payload["questions"]} == {"python-1", "react-1", "docker-1"}
    assert all(q["href"].startswith("/goals/one/practice?question_id=") for q in payload["questions"])
    for cross in [f"materials/{selected['resume_id']}", f"packs/{item['id']}", f"packs/{item['id']}/markdown"]:
        assert client.get("/goals/two/prep/" + cross).status_code == 404
    assert client.post("/goals/two/prep/packs", json=selected).status_code == 404
    assert client.get("/goals/two/prep/packs").json() == []
    assert client.get("/goals/one/prep/materials", headers={"Origin": "https://external.example"}).status_code == 403
    assert client.get("/goals/unknown/prep/materials").status_code == 404
    revised = client.post("/goals/one/prep/packs/" + item["id"] + "/revision", json={"notes": "先练案例，再完成限时答题。"})
    assert revised.status_code == 201 and revised.json()["version"] == 2
    download = client.get("/goals/one/prep/packs/" + revised.json()["id"] + "/markdown")
    assert download.status_code == 200 and "prep-pack-v2.md" in download.headers["content-disposition"]
    assert "先练案例" in download.text and "question_id=python-1" in download.text
    old = client.get("/goals/one/prep/packs/" + item["id"]).json()
    assert "notes" not in old["payload"]
    deleted = client.delete("/goals/one/prep/materials/" + selected["resume_id"])
    assert deleted.json() == {"deleted": True, "deleted_versions": 2}
    assert client.get("/goals/one/prep/packs").json() == []
    assert client.get("/goals/one/prep/materials/" + selected["jd_id"]).status_code == 200


def test_model_mode_requires_exact_confirmed_preview(client, monkeypatch):
    selected = _prepare(client)
    call_args = []

    async def mocked(text):
        call_args.append(text)
        return [{"text": "准备 Python 的案例和量化复盘。", "refs": ["J1", "R1"]}]

    monkeypatch.setattr(pack, "model_actions", mocked)
    args = {**selected, "mode": "workbuddy"}
    assert client.post("/goals/one/prep/packs", json=args).status_code == 409
    assert client.post("/goals/one/prep/packs", json={**args, "approved_preview": "a" * 64}).status_code == 409
    preview = client.post("/goals/one/prep/preview", json=selected).json()
    assert "Python" in preview["gateway_text"] and "candidate@" not in preview["gateway_text"]
    assert "简历.md" not in preview["gateway_text"]
    assert not call_args
    generated = client.post("/goals/one/prep/packs", json={**args, "approved_preview": preview["approval"]})
    assert generated.status_code == 201
    assert generated.json()["payload"]["actions"][0]["refs"] == ["J1", "R1"]
    assert call_args == [preview["gateway_text"]]

    async def failed(_):
        raise store.PrepError("模型暂不可用，未保存", 502)

    monkeypatch.setattr(pack, "model_actions", failed)
    assert client.post("/goals/one/prep/packs", json={**args, "approved_preview": preview["approval"]}).status_code == 502
    assert len(client.get("/goals/one/prep/packs").json()) == 1


def test_upload_bounds_formats_and_sanitized_filename(client, monkeypatch):
    monkeypatch.setattr(documents, "MAX_UPLOAD", 32)
    too_large = _upload(client, name="sample.txt", content=b"a" * 33)
    assert too_large.status_code == 413
    assert _upload(client, name="sample.exe", content=b"not a document").status_code == 422
    assert _upload(client, name="sample.txt", content=b"\x00\x11").status_code == 422
    item = _upload(client, name="../x/sample.TXT", content="Python 测试".encode()).json()
    assert item["name"] == "sample.TXT"
    assert len(client.get("/goals/one/prep/materials").json()) == 1
    assert client.get("/goals/one/prep/materials/....").status_code == 422


def test_docx_tables_and_pdf_original_page_numbers():
    from docx import Document
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    with BytesIO() as stream:
        doc = Document()
        doc.add_paragraph("Synthetic case")
        doc.add_table(rows=1, cols=1).cell(0, 0).text = "Python fixture"
        doc.save(stream)
        _, sections = documents.extract_material(stream.getvalue(), "test.docx")
    assert "Python fixture" in sections[0]["text"]

    with BytesIO() as stream:
        pdf = PdfWriter()
        pdf.add_blank_page(width=200, height=200)
        page = pdf.add_blank_page(width=200, height=200)
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({
                NameObject("/F1"): DictionaryObject({
                    NameObject("/Type"): NameObject("/Font"),
                    NameObject("/Subtype"): NameObject("/Type1"),
                    NameObject("/BaseFont"): NameObject("/Helvetica"),
                })
            })
        })
        contents = DecodedStreamObject()
        contents.set_data(b"BT /F1 12 Tf 24 120 Td (Python synthetic case) Tj ET")
        page[NameObject("/Contents")] = contents
        pdf.write(stream)
        _, sections = documents.extract_material(stream.getvalue(), "test.pdf")
    assert sections == [{"location": "第 2 页", "text": "Python synthetic case"}]
    with BytesIO() as stream:
        with ZipFile(stream, "w") as bad:
            bad.writestr("not-a-word-document.txt", "synthetic")
        with pytest.raises(documents.ExtractionError):
            documents.extract_material(stream.getvalue(), "invalid.docx")


def test_stream_limit_without_content_length_and_no_store(client, monkeypatch):
    monkeypatch.setattr(documents, "MAX_UPLOAD", 20)
    response = client.post("/goals/one/prep/materials/upload?kind=resume",
                           content=iter([b"a" * 11, b"b" * 11]),
                           headers={"X-Material-Filename": "stream.txt"})
    assert response.status_code == 413
    assert client.get("/goals/one/prep/materials").headers["cache-control"] == "no-store"


def test_heading_is_not_requirement_and_partial_evidence_does_not_hide_gaps(client):
    selected = _prepare(client)
    jd = client.post("/goals/one/prep/materials/paste", json={
        "text": "# 合成岗位要求\n- 熟悉 Python、Redis 和机器学习。"
    }).json()
    chosen = {**selected, "jd_id": jd["id"]}
    preview = client.post("/goals/one/prep/preview", json=chosen).json()
    rows = preview["payload"]["evidence"]
    assert len(rows) == 1 and "熟悉 Python" in rows[0]["requirement"]["text"]
    assert rows[0]["evidence"] and rows[0]["missing_keywords"] == ["Redis", "机器学习"]


@pytest.mark.parametrize("verified", [False, True])
def test_model_rejects_unverified_gateway_or_fabricated_references(monkeypatch, verified):
    import asyncio
    import json
    import httpx

    forwarded = []

    def handler(request):
        if request.url.path == "/api/hello":
            return httpx.Response(200, json={"name": "magpie" if verified else "other"})
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": pack.MODEL, "owned_by": "workbuddy"}]})
        assert request.url.path == "/v1/messages"
        forwarded.append(json.loads(request.content))
        return httpx.Response(200, json={"content": [{"type": "text", "text": json.dumps({
            "actions": [{"text": "先准备一段案例。", "refs": ["R999"]}],
        })}]})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(pack, "_profile", lambda: ("http://127.0.0.1:1", "synthetic"))
    monkeypatch.setattr(pack.httpx, "AsyncClient",
                        lambda **kw: real_client(**kw, transport=httpx.MockTransport(handler)))
    text = json.dumps({"excerpts": [{"jd_ref": "J1", "requirement": "合成岗位。"}]})
    with pytest.raises(store.PrepError, match="未保存"):
        asyncio.run(pack.model_actions(text))
    if verified:
        assert forwarded[0]["messages"] == [{"role": "user", "content": text}]
        assert "tools" not in forwarded[0]
    else:
        assert forwarded == []
