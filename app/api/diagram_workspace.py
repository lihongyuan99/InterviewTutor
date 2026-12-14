"""Private image material previews and scoped architecture question cards."""

from typing import Annotated, Literal
from urllib.parse import unquote

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool

from app.api.prep_workspace import Approval, Goal, Key, _goal
from app.prep import diagrams, documents, pack, store

router = APIRouter(prefix="/goals/{goal_id}/diagrams", dependencies=[Depends(_goal)])


class Analyze(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approved_preview: Approval
    consent: Literal[True]


class Confirm(BaseModel):
    model_config = ConfigDict(extra="forbid")
    observations: diagrams.Observations
    reviewed: Literal[True]


def _fail(exc: store.PrepError):
    return HTTPException(exc.status, str(exc))


@router.get("")
def list_images(goal_id: Goal):
    return diagrams.images(goal_id)


@router.post("", status_code=201)
async def upload(
    goal_id: Goal, request: Request,
    filename: Annotated[str, Header(alias="X-Material-Filename", max_length=1200)],
):
    name = documents.clean_name(unquote(filename))
    if not name:
        raise HTTPException(422, "图片名不能为空")
    size = request.headers.get("content-length")
    if size and (not size.isdecimal() or len(size) > 12 or int(size) > diagrams.MAX_INPUT):
        raise HTTPException(413, "图片大小不能超过 4 MiB")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > diagrams.MAX_INPUT:
            raise HTTPException(413, "图片大小不能超过 4 MiB")
        data.extend(chunk)
    try:
        return await run_in_threadpool(diagrams.add_image, goal_id, name, bytes(data))
    except store.PrepError as exc:
        raise _fail(exc) from exc
    except ImportError as exc:
        raise HTTPException(503, "本机缺少图片处理依赖，请安装项目 requirements.txt") from exc


# Static artifact routes before the parameterized routes.
@router.get("/cards")
def cards(goal_id: Goal):
    return diagrams.list_artifacts(goal_id)


@router.get("/cards/{key}")
def get_card(goal_id: Goal, key: Key):
    try:
        return diagrams.get_artifact(goal_id, key)
    except store.PrepError as exc:
        raise _fail(exc) from exc


@router.get("/cards/{key}/markdown", response_class=PlainTextResponse)
def download(goal_id: Goal, key: Key):
    try:
        article = diagrams.get_artifact(goal_id, key)
        return PlainTextResponse(diagrams.markdown(article), media_type="text/markdown", headers={
            "Content-Disposition": f'attachment; filename="architecture-card-{key[:8]}.md"',
            "Cache-Control": "no-store",
        })
    except store.PrepError as exc:
        raise _fail(exc) from exc


@router.delete("/cards/{key}")
def delete_card(goal_id: Goal, key: Key):
    try:
        return diagrams.delete_artifact(goal_id, key)
    except store.PrepError as exc:
        raise _fail(exc) from exc


@router.get("/{key}")
def preview(goal_id: Goal, key: Key):
    try:
        info, _ = diagrams.image(goal_id, key)
        return {**info, "approval": diagrams.approval(goal_id, info), "instructions": diagrams.MODEL_PROMPT,
                "destination": "本机 Magpie → 腾讯 WorkBuddy V4.1 Flash"}
    except store.PrepError as exc:
        raise _fail(exc) from exc


@router.get("/{key}/image")
def image(goal_id: Goal, key: Key):
    try:
        info, content = diagrams.image(goal_id, key)
        return Response(content=content, media_type=info["mime"], headers={
            "Cache-Control": "no-store", "Content-Security-Policy": "default-src 'none'",
            "Cross-Origin-Resource-Policy": "same-site", "X-Content-Type-Options": "nosniff",
        })
    except store.PrepError as exc:
        raise _fail(exc) from exc


@router.delete("/{key}")
def delete_image(goal_id: Goal, key: Key):
    try:
        return diagrams.remove_image(goal_id, key)
    except store.PrepError as exc:
        raise _fail(exc) from exc


@router.post("/{key}/analyze")
async def analyze(goal_id: Goal, key: Key, payload: Analyze):
    try:
        info, content = await run_in_threadpool(diagrams.image, goal_id, key)
        pack.verify_approval(diagrams.approval(goal_id, info), payload.approved_preview)
        observations = await diagrams.model_observations(info["mime"], content)
        return await run_in_threadpool(diagrams.save_observations, goal_id, key, observations)
    except store.PrepError as exc:
        raise _fail(exc) from exc


@router.post("/{key}/cards", status_code=201)
def confirm(goal_id: Goal, key: Key, payload: Confirm):
    try:
        return diagrams.make_artifact(goal_id, key, payload.observations)
    except store.PrepError as exc:
        raise _fail(exc) from exc
