"""Private portfolio results from explicitly approved, factual briefs."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import StringConstraints

from app.api.prep_workspace import Goal, Key, _goal
from app.portfolio import sheet, versions
from app.prep import store

SCOPED_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
router = APIRouter(prefix="/goals/{goal_id}/portfolio", dependencies=[Depends(_goal)])


class ConfirmSheet(sheet.SheetSpec):
    reviewed: Literal[True]
    approval: Annotated[str, StringConstraints(min_length=99, max_length=112)]


def _error(exc: store.PrepError):
    return HTTPException(exc.status, str(exc), headers=SCOPED_HEADERS)


@router.get("/capabilities")
def capabilities(goal_id: Goal):
    return {"sheet": True}


@router.post("/brief")
def preview_brief(goal_id: Goal, payload: sheet.SheetSpec):
    try:
        return versions.preview(goal_id, payload)
    except store.PrepError as exc:
        raise _error(exc) from exc


@router.get("/sheets")
def list_sheets(goal_id: Goal):
    return versions.list_sheets(goal_id)


@router.post("/sheets", status_code=201)
def confirm_sheet(goal_id: Goal, payload: ConfirmSheet):
    try:
        fields = payload.model_dump(exclude={"reviewed", "approval"})
        return versions.create(goal_id, sheet.SheetSpec.model_validate(fields), payload.approval)
    except store.PrepError as exc:
        raise _error(exc) from exc


@router.get("/sheets/{key}")
def saved_sheet(goal_id: Goal, key: Key):
    try:
        return versions.get(goal_id, key)
    except store.PrepError as exc:
        raise _error(exc) from exc


@router.get("/sheets/{key}/file")
def sheet_file(goal_id: Goal, key: Key, mode: Literal["svg", "print"] = "svg"):
    try:
        item = versions.get(goal_id, key)
        svg = sheet.render_document(item["brief"])
    except store.PrepError as exc:
        raise _error(exc) from exc
    if mode == "print":
        return Response(sheet.printable(svg), media_type="text/html", headers=SCOPED_HEADERS)
    return Response(svg, media_type="image/svg+xml", headers={
        **SCOPED_HEADERS, "Content-Disposition": f'inline; filename="architecture-brief-v{item["version"]}.svg"',
        "Content-Security-Policy": "default-src 'none'; sandbox",
    })


@router.delete("/sheets/{key}", status_code=204)
def remove_sheet(goal_id: Goal, key: Key):
    try:
        versions.delete(goal_id, key)
        return Response(status_code=204, headers=SCOPED_HEADERS)
    except store.PrepError as exc:
        raise _error(exc) from exc
