"""Immutable, explicitly approved local portfolio brief versions."""

from contextlib import contextmanager
import hashlib
import hmac
import json
import re
import secrets
import time
from uuid import uuid4

from app.portfolio import sheet
from app.prep import diagrams, store

_KEY = secrets.token_bytes(32)
_TTL = 600
_MAX_VERSIONS = 20


def _payload(spec: sheet.SheetSpec, observations: dict) -> dict:
    modules, uncertainties = sheet.select(spec, observations)
    return {"title": sheet.clean_line(spec.title), "card_id": spec.card_id,
            "modules": modules, "uncertainties": uncertainties,
            "selection": [sorted(spec.modules), sorted(spec.uncertainties)]}


def _signature(goal: str, document: dict, nonce: str, issued: int) -> str:
    raw = json.dumps(["architecture-brief:v1", goal, document, nonce, issued],
                     sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hmac.new(_KEY, raw.encode(), hashlib.sha256).hexdigest()


def preview(goal: str, spec: sheet.SheetSpec) -> dict:
    card = diagrams.get_artifact(goal, spec.card_id)["payload"]
    document = _payload(spec, card["observations"])
    # Check the exact layout before asking a person to confirm the brief.
    sheet.render_document(document)
    nonce, issued = uuid4().hex, int(time.time())
    token = f"{issued}.{nonce}.{_signature(goal, document, nonce, issued)}"
    return {"brief": document, "approval": token}


@contextmanager
def _db():
    with diagrams._db() as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS portfolio_sheets (
                goal_id TEXT NOT NULL, id TEXT NOT NULL, version INTEGER NOT NULL, approval TEXT NOT NULL,
                created_at TEXT NOT NULL, brief TEXT NOT NULL,
                PRIMARY KEY (goal_id,id), UNIQUE(goal_id,version), UNIQUE(goal_id,approval)
            );
            CREATE TABLE IF NOT EXISTS portfolio_sheet_versions (
                goal_id TEXT PRIMARY KEY, version INTEGER NOT NULL
            );
        """)
        yield db


def _item(row) -> dict:
    if row is None:
        raise store.PrepError("当前目标中没有这一页展示稿", 404)
    result = dict(row)
    result["brief"] = json.loads(result["brief"])
    return result


_PUBLIC_FIELDS = "id, version, created_at, brief"


def create(goal: str, spec: sheet.SheetSpec, token: str) -> dict:
    if not re.fullmatch(r"\d{1,12}\.[0-9a-f]{32}\.[0-9a-f]{64}", token):
        raise store.PrepError("请先预览并确认这份展示简报", 409)
    timestamp, nonce, mac = token.split(".")
    issued = int(timestamp)
    token_digest = hashlib.sha256(token.encode()).hexdigest()
    with _db() as db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute(f"SELECT {_PUBLIC_FIELDS} FROM portfolio_sheets WHERE goal_id=? AND approval=?",
                              (goal, token_digest)).fetchone()
        if existing:
            item = _item(existing)
            approved = item["brief"]
            if (approved["card_id"] != spec.card_id or approved["title"] != sheet.clean_line(spec.title)
                    or approved["selection"] != [sorted(spec.modules), sorted(spec.uncertainties)]):
                raise store.PrepError("选择已经改变，请重新预览简报", 409)
            return item
        row = db.execute("SELECT payload FROM diagram_artifacts WHERE goal_id=? AND id=?",
                         (goal, spec.card_id)).fetchone()
        if row is None:
            raise store.PrepError("原题卡已不存在，请重新选择", 409)
        document = _payload(spec, json.loads(row[0])["observations"])
        if not 0 <= time.time() - issued < _TTL or not hmac.compare_digest(
            mac, _signature(goal, document, nonce, issued),
        ):
            raise store.PrepError("简报已修改或确认已过期，请重新预览；现有版本未改动", 409)
        if db.execute("SELECT COUNT(*) FROM portfolio_sheets WHERE goal_id=?", (goal,)).fetchone()[0] >= _MAX_VERSIONS:
            raise store.PrepError("已保存 20 份展示稿，请先删除不用的版本", 409)
        sequence = db.execute("""INSERT INTO portfolio_sheet_versions(goal_id,version) VALUES (?,1)
            ON CONFLICT(goal_id) DO UPDATE SET version=version+1 RETURNING version""", (goal,)).fetchone()[0]
        key, created = uuid4().hex, store._now()
        db.execute("INSERT INTO portfolio_sheets VALUES (?, ?, ?, ?, ?, ?)",
                   (goal, key, sequence, token_digest, created, json.dumps(document, ensure_ascii=False)))
        return {"id": key, "version": sequence, "created_at": created, "brief": document}


def list_sheets(goal: str) -> list[dict]:
    with _db() as db:
        items = [_item(row) for row in db.execute(
            f"SELECT {_PUBLIC_FIELDS} FROM portfolio_sheets WHERE goal_id=? ORDER BY version DESC", (goal,),
        )]
    return [{**{k: item[k] for k in ("id", "version", "created_at")}, "title": item["brief"]["title"]} for item in items]


def get(goal: str, key: str) -> dict:
    with _db() as db:
        return _item(db.execute(f"SELECT {_PUBLIC_FIELDS} FROM portfolio_sheets WHERE goal_id=? AND id=?",
                                (goal, key)).fetchone())


def delete(goal: str, key: str):
    with _db() as db:
        if not db.execute("DELETE FROM portfolio_sheets WHERE goal_id=? AND id=?", (goal, key)).rowcount:
            raise store.PrepError("当前目标中没有这一页展示稿", 404)
