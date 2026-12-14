"""Goal-scoped local materials and explicit preparation-pack actions."""

from typing import Annotated, Literal
from urllib.parse import unquote, urlsplit

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict, StringConstraints
from starlette.concurrency import run_in_threadpool

from app.core import memory
from app.prep import documents, pack, store
from app.resume.extract import ExtractionError

Goal = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,128}$")]
Key = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{32}$")]
Approval = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
Kind = Literal["resume", "jd", "reference"]


def _goal(goal_id: Goal, request: Request, response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"
    # The rest of the app may accept cross-origin localhost development traffic,
    # but a website cannot read these local materials by using permissive CORS.
    origin = request.headers.get("origin")
    if origin:
        try:
            source = urlsplit(origin)
            target = request.url
            loopback = {"localhost", "127.0.0.1", "::1"}
            same_origin = source.netloc == target.netloc and source.scheme == target.scheme
            local_dev = source.hostname in loopback and target.hostname in loopback
            if source.scheme not in {"http", "https"} or not (same_origin or local_dev):
                raise HTTPException(403, "材料仅在本工作台可用")
        except ValueError as exc:
            raise HTTPException(403, "材料仅在本工作台可用") from exc
    task = memory.get_task(goal_id)
    if not task or task.get("kind") != "interview_goal":
        raise HTTPException(404, "找不到当前面试目标")


router = APIRouter(prefix="/goals/{goal_id}/prep", dependencies=[Depends(_goal)])


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    resume_id: Key
    jd_id: Key


class Generate(Selection):
    mode: Literal["local", "workbuddy"] = "local"
    approved_preview: Approval | None = None


class Pasted(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["jd"] = "jd"
    name: Annotated[str, StringConstraints(max_length=140)] = "粘贴的岗位 JD"
    text: Annotated[str, StringConstraints(min_length=1, max_length=documents.MAX_PASTE)]


class Notes(BaseModel):
    model_config = ConfigDict(extra="forbid")
    notes: Annotated[str, StringConstraints(max_length=1600)]


def _fail(exc: store.PrepError) -> HTTPException:
    return HTTPException(exc.status, str(exc))


@router.get("/materials")
def list_materials(goal_id: Goal):
    return store.materials(goal_id)


@router.post("/materials/upload", status_code=201)
async def upload(
    goal_id: Goal, request: Request, kind: Kind,
    filename: Annotated[str, Header(alias="X-Material-Filename", max_length=1200)],
):
    name = documents.clean_name(unquote(filename))
    if not name:
        raise HTTPException(422, "文件名不能为空")
    size = request.headers.get("content-length")
    if size and (not size.isdecimal() or len(size) > 12 or int(size) > documents.MAX_UPLOAD):
        raise HTTPException(413, "单文件不能超过 4 MiB")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > documents.MAX_UPLOAD:
            raise HTTPException(413, "单文件不能超过 4 MiB")
        data.extend(chunk)
    try:
        source, sections = await run_in_threadpool(documents.extract_material, bytes(data), name)
        return await run_in_threadpool(store.add_material, goal_id, kind, name, source, sections)
    except ExtractionError as exc:
        # Do not expose parser diagnostics or local paths to the client.
        message = str(exc)
        if exc.__cause__ is not None and not message.startswith(("PDF 无法", "Word 文档无法")):
            message = "无法从文件中提取文本，请检查文件格式或改用 TXT"
        raise HTTPException(422, message) from exc
    except store.PrepError as exc:
        raise _fail(exc) from exc


@router.post("/materials/paste", status_code=201)
def paste(goal_id: Goal, payload: Pasted):
    try:
        name = documents.clean_name(payload.name) or "粘贴的岗位 JD"
        return store.add_material(goal_id, "jd", name, "paste", documents.sectionize(payload.text, markdown=True))
    except ExtractionError as exc:
        raise HTTPException(422, str(exc)) from exc
    except store.PrepError as exc:
        raise _fail(exc) from exc


@router.get("/materials/{key}")
def material(goal_id: Goal, key: Key):
    try:
        return store.get_material(goal_id, key)
    except store.PrepError as exc:
        raise _fail(exc) from exc


@router.delete("/materials/{key}")
def remove_material(goal_id: Goal, key: Key):
    try:
        return store.delete_material(goal_id, key)
    except store.PrepError as exc:
        raise _fail(exc) from exc


@router.post("/preview")
def preview(goal_id: Goal, payload: Selection):
    try:
        result, text, revision = pack.prepare(goal_id, payload.resume_id, payload.jd_id)
        return {"payload": result, "gateway_text": text, "system_prompt": pack.PROMPT,
                "approval": revision, "destination": "本机 Magpie → 腾讯 WorkBuddy V4.1 Flash"}
    except store.PrepError as exc:
        raise _fail(exc) from exc


@router.get("/packs")
def list_packs(goal_id: Goal):
    return store.packs(goal_id)


@router.post("/packs", status_code=201)
async def generate(goal_id: Goal, payload: Generate):
    try:
        result, text, version = await run_in_threadpool(pack.prepare, goal_id, payload.resume_id, payload.jd_id)
        if payload.mode == "workbuddy":
            pack.verify_approval(version, payload.approved_preview)
            result["actions"] = await pack.model_actions(text)
        else:
            result["actions"] = pack.local_actions(result["evidence"])
        return await run_in_threadpool(
            store.save_pack, goal_id, payload.resume_id, payload.jd_id, payload.mode, result,
        )
    except store.PrepError as exc:
        raise _fail(exc) from exc


@router.get("/packs/{key}")
def prep_pack(goal_id: Goal, key: Key):
    try:
        return store.get_pack(goal_id, key)
    except store.PrepError as exc:
        raise _fail(exc) from exc


@router.post("/packs/{key}/revision", status_code=201)
def revise(goal_id: Goal, key: Key, payload: Notes):
    try:
        item = store.get_pack(goal_id, key)
        content = {**item["payload"], "notes": payload.notes.strip()}
        return store.save_pack(goal_id, item["resume_id"], item["jd_id"], item["mode"], content)
    except store.PrepError as exc:
        raise _fail(exc) from exc


@router.get("/packs/{key}/markdown", response_class=PlainTextResponse)
def download(goal_id: Goal, key: Key):
    try:
        item = store.get_pack(goal_id, key)
        return PlainTextResponse(pack.markdown(item), media_type="text/markdown; charset=utf-8", headers={
            "Content-Disposition": f'attachment; filename="prep-pack-v{item["version"]}.md"',
            "Cache-Control": "no-store",
        })
    except store.PrepError as exc:
        raise _fail(exc) from exc


@router.delete("/packs/{key}")
def remove_pack(goal_id: Goal, key: Key):
    try:
        return store.delete_pack(goal_id, key)
    except store.PrepError as exc:
        raise _fail(exc) from exc
