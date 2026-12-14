"""Opt-in portfolio covers, bound to one WorkBuddy subscription request."""

from __future__ import annotations

import asyncio
import base64
from contextlib import contextmanager
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
from uuid import uuid4

import httpx

from app.prep import diagrams, store

MODEL = "workbuddy/hunyuan-image-alpha"
DESTINATION = "本机 Magpie → 腾讯 WorkBuddy · Hunyuan Image Alpha"
NOTICE = "仅生成 1 张，会使用已有 WorkBuddy 额度；最终扣点以 WorkBuddy 为准。本应用不会购买额度，也不会切换模型。"
PREFIX = (
    "Create one abstract editorial cover illustration for a software engineering portfolio. "
    "Illustrative only: no people, text, logos, screenshots, documents, metrics, or factual architecture diagram. "
    "Clean ivory background, indigo and teal forms, generous negative space. Design motif: "
)
_MAX_JSON = 8 * 1024 * 1024
_MAX_JOBS_PER_GOAL = 5
_MAX_JOBS_TOTAL = 30
_MAX_ACTIVE = 2
_RUN_TIMEOUT = 150
_LEASE = 165
_APPROVAL_TTL = 600
# Require an existing cushion. This is not a provider price or a spend cap.
_ALLOWANCE_CHECK = 12
_KEY = secrets.token_bytes(32)
logger = logging.getLogger(__name__)
_live: set[asyncio.Task] = set()


def enabled() -> bool:
    return os.getenv("PORTFOLIO_COVER_ENABLED", "true").lower().strip() in {"true", "1", "yes", "on"}


def _gateway() -> httpx.AsyncClient:
    raw_port = os.getenv("PORTFOLIO_MAGPIE_PORT", "3425")
    if not re.fullmatch(r"[0-9]{1,5}", raw_port) or not 1 <= int(raw_port) <= 65535:
        raise store.PrepError("本机 Magpie 作品集端口配置无效", 503)
    return httpx.AsyncClient(
        base_url=f"http://127.0.0.1:{raw_port}", trust_env=False, follow_redirects=False,
        timeout=httpx.Timeout(138, connect=2),
        headers={"Authorization": "Bearer magpie-interviewtutor"},
    )


async def _json(client: httpx.AsyncClient, method: str, path: str, **kwargs):
    async with client.stream(method, path, **kwargs) as answer:
        answer.raise_for_status()
        data = bytearray()
        async for block in answer.aiter_bytes():
            if len(data) + len(block) > _MAX_JSON:
                raise store.PrepError("Magpie 返回内容过大。未保存封面，也不会自动再生成。", 502)
            data.extend(block)
    return json.loads(data)


def _rows(doc) -> list[dict]:
    if not isinstance(doc, dict) or not isinstance(doc.get("data"), list):
        raise ValueError("unexpected catalogue shape")
    return [row for row in doc["data"] if isinstance(row, dict)]


def _can_draw(quota: dict) -> bool:
    windows = quota.get("windows")
    if not isinstance(windows, list):
        return False
    # Avoid double counting the included and purchased/additional pools.
    return any(
        isinstance(w, dict) and w.get("unit") == "credits" and w.get("name") in {"Total credits", "Credits"}
        and type(w.get("remaining")) in {int, float} and w["remaining"] >= _ALLOWANCE_CHECK
        for w in windows
    )


async def _account(client: httpx.AsyncClient) -> str:
    if not enabled():
        raise store.PrepError("AI 封面功能已在本机关闭", 503)
    hello = await _json(client, "GET", "/api/hello")
    if not isinstance(hello, dict) or hello.get("name") != "magpie":
        raise store.PrepError("本机 Magpie 未就绪", 503)
    models = _rows(await _json(client, "GET", "/v1/models", params={"kind": "image"}))
    if not any(m.get("id") == MODEL and m.get("owned_by") == "workbuddy" and m.get("kind") == "image" for m in models):
        raise store.PrepError("未在 Magpie 启用 WorkBuddy Hunyuan Image Alpha", 503)
    accounts = [a for a in _rows(await _json(client, "GET", "/v1/magpie/accounts"))
                if a.get("provider") == "workbuddy" and a.get("on") is True]
    # Refuse a provider with enabled API-key members rather than risk route fallback.
    if not accounts or any(a.get("kind") != "account" for a in accounts):
        raise store.PrepError("无法把封面限定到已有 WorkBuddy 订阅额度；没有开始生成", 503)
    pins = {a["pin"] for a in accounts if isinstance(a.get("pin"), str) and re.fullmatch(r"[!-~]{1,220}", a["pin"])}
    quotas = [q for q in _rows(await _json(client, "GET", "/v1/magpie/quotas"))
              if q.get("provider") == "workbuddy" and q.get("kind") == "subscription"
              and isinstance(q.get("pin"), str) and q["pin"] in pins and _can_draw(q)]
    if not quotas:
        raise store.PrepError("未确认现有 WorkBuddy 额度足够；没有开始生成", 409)
    quotas.sort(key=lambda q: (not bool(q.get("last")), q["pin"]))
    return quotas[0]["pin"]


async def select_account() -> str:
    try:
        async with _gateway() as client:
            return await asyncio.wait_for(_account(client), timeout=8)
    except (httpx.HTTPError, ValueError, asyncio.TimeoutError) as exc:
        if isinstance(exc, store.PrepError):
            raise
        raise store.PrepError("无法核验本机 Magpie 和 WorkBuddy 额度；没有开始生成", 503) from exc


def prompt_for(motif: str) -> str:
    motif = motif.strip()
    # No source fields or uploads are ever accepted here. Also reject obvious secrets/contact data.
    if not 2 <= len(motif) <= 260 or re.search(
        r"[\x00-\x1f\x7f]|https?://|@|(?:\d[ -]?){8,}|(?:secret|token|password|api.key)\s*[:=]|"
        r"身份证|手机号|家庭住址|私密|附件|我的简历|上传的",
        motif, re.IGNORECASE,
    ):
        raise store.PrepError("请输入 2–260 字的公开画面描述，不放文件、网址、联系方式或凭据", 422)
    return PREFIX + motif


def _signature(goal_id: str, prompt: str, account: str, issued: str, nonce: str) -> str:
    payload = json.dumps([goal_id, prompt, account, MODEL, issued, nonce], separators=(",", ":"), ensure_ascii=False)
    return hmac.new(_KEY, payload.encode(), hashlib.sha256).hexdigest()


def new_approval(goal: str, prompt: str, account: str) -> str:
    issued, nonce = str(int(time.time())), uuid4().hex
    return f"{issued}.{nonce}.{_signature(goal, prompt, account, issued, nonce)}"


def verified_approval(goal: str, prompt: str, account: str, approval: str) -> str:
    parts = approval.split(".")
    if len(parts) != 3 or not re.fullmatch(r"\d{1,12}\.[a-f0-9]{32}\.[a-f0-9]{64}", approval):
        raise store.PrepError("请先预览并确认这次 WorkBuddy 请求", 409)
    issued, nonce, sig = parts
    if not 0 <= time.time() - int(issued) < _APPROVAL_TTL or not hmac.compare_digest(
        sig, _signature(goal, prompt, account, issued, nonce),
    ):
        raise store.PrepError("预览已过期或画面、WorkBuddy 额度来源已变化，请重新确认", 409)
    return hashlib.sha256(approval.encode()).hexdigest()


@contextmanager
def _db():
    with store.connection() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS portfolio_cover_jobs (
                goal_id TEXT NOT NULL, id TEXT NOT NULL, approval TEXT NOT NULL UNIQUE,
                status TEXT NOT NULL, started_at REAL NOT NULL, error TEXT,
                mime TEXT, picture BLOB, PRIMARY KEY(goal_id, id)
            )
        """)
        yield db


_PUBLIC_FIELDS = "id, status, started_at, error, mime"


def _public(row) -> dict:
    if row is None:
        raise store.PrepError("当前目标中没有这项封面任务", 404)
    result = dict(row)
    if result["status"] in {"queued", "running"} and time.time() - result["started_at"] >= _LEASE:
        result.update(status="interrupted", error="处理已中断，未自动重试。若曾提交给 WorkBuddy，可能已计入额度。")
    return result


def jobs(goal: str) -> list[dict]:
    with _db() as db:
        return [_public(row) for row in db.execute(
            f"SELECT {_PUBLIC_FIELDS} FROM portfolio_cover_jobs WHERE goal_id=? ORDER BY started_at DESC",
            (goal,),
        )]


def by_approval(goal: str, approval: str) -> dict | None:
    fingerprint = hashlib.sha256(approval.encode()).hexdigest()
    with _db() as db:
        row = db.execute(
            f"SELECT {_PUBLIC_FIELDS} FROM portfolio_cover_jobs WHERE goal_id=? AND approval=?",
            (goal, fingerprint),
        ).fetchone()
    return _public(row) if row else None


def job(goal: str, key: str) -> dict:
    with _db() as db:
        return _public(db.execute(f"SELECT {_PUBLIC_FIELDS} FROM portfolio_cover_jobs WHERE goal_id=? AND id=?",
                                  (goal, key)).fetchone())


def create(goal: str, fingerprint: str) -> tuple[dict, bool]:
    now = time.time()
    with _db() as db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute(
            f"SELECT {_PUBLIC_FIELDS} FROM portfolio_cover_jobs WHERE goal_id=? AND approval=?",
            (goal, fingerprint),
        ).fetchone()
        if existing:
            return _public(existing), False
        active = "status IN ('queued','running') AND started_at > ?"
        same_goal_active = db.execute(
            f"SELECT 1 FROM portfolio_cover_jobs WHERE {active} AND goal_id=?",
            (now - _LEASE, goal),
        ).fetchone()
        all_active = db.execute(f"SELECT COUNT(*) FROM portfolio_cover_jobs WHERE {active}",
                                (now - _LEASE,)).fetchone()[0]
        if same_goal_active or all_active >= _MAX_ACTIVE:
            raise store.PrepError("还有封面任务在进行中，请等待结果，不要重复扣点", 409)
        if db.execute("SELECT COUNT(*) FROM portfolio_cover_jobs WHERE goal_id=?", (goal,)).fetchone()[0] >= _MAX_JOBS_PER_GOAL \
                or db.execute("SELECT COUNT(*) FROM portfolio_cover_jobs").fetchone()[0] >= _MAX_JOBS_TOTAL:
            raise store.PrepError("本机封面任务已达保存上限，请删除不再需要的结果后重试", 409)
        key = uuid4().hex
        db.execute("INSERT INTO portfolio_cover_jobs VALUES (?, ?, ?, 'queued', ?, NULL, NULL, NULL)",
                   (goal, key, fingerprint, now))
        return {"id": key, "status": "queued", "started_at": now, "error": None, "mime": None}, True


def delete(goal: str, key: str):
    with _db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = _public(db.execute(f"SELECT {_PUBLIC_FIELDS} FROM portfolio_cover_jobs WHERE goal_id=? AND id=?",
                                 (goal, key)).fetchone())
        if row["status"] in {"queued", "running"}:
            raise store.PrepError("封面还在生成，无法撤回已提交的 WorkBuddy 请求", 409)
        # Keep short-lived approval tombstones so a lost HTTP response/resent request cannot buy a second image.
        db.execute("UPDATE portfolio_cover_jobs SET status='deleted',mime=NULL,picture=NULL,error=NULL WHERE goal_id=? AND id=?",
                   (goal, key))
        db.execute("DELETE FROM portfolio_cover_jobs WHERE status='deleted' AND started_at < ?",
                   (time.time() - _APPROVAL_TTL,))


def result(goal: str, key: str) -> tuple[str, bytes]:
    with _db() as db:
        row = db.execute("SELECT mime,picture FROM portfolio_cover_jobs WHERE goal_id=? AND id=? AND status='succeeded'",
                         (goal, key)).fetchone()
        if not row or row["mime"] not in {"image/png", "image/jpeg"} or not row["picture"]:
            raise store.PrepError("这张封面没有可下载的本机结果", 404)
        return row["mime"], row["picture"]


def _decode(answer) -> tuple[str, bytes]:
    items = _rows(answer)
    if len(items) != 1 or not isinstance(items[0].get("b64_json"), str):
        # Do not fetch, return, embed, or retain any vendor URL (including signed COS URLs).
        raise store.PrepError("Magpie 未返回可保存的图片字节。未读取外部链接，也没有自动重生成。", 502)
    try:
        data = base64.b64decode(items[0]["b64_json"], validate=True)
    except (ValueError, TypeError) as exc:
        raise store.PrepError("生成的封面数据不完整，没有自动重试", 502) from exc
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        name = "cover.png"
    elif data.startswith(b"\xff\xd8\xff"):
        name = "cover.jpg"
    elif data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        name = "cover.webp"
    else:
        raise store.PrepError("Magpie 的结果不是受支持的静态图片", 502)
    mime, _, _, clean = diagrams.normalize_image(data, name)
    return mime, clean


async def _request(prompt: str, account: str, session: str) -> tuple[str, bytes]:
    async with _gateway() as client:
        response = await _json(client, "POST", "/v1/images/generations", headers={
            "X-Magpie-Account": account, "X-Magpie-Session": "interviewtutor-cover-" + session,
        }, json={
            "model": MODEL, "prompt": prompt, "n": 1, "size": "1024x1024", "response_format": "b64_json",
        })
    # Raster decode has CPU/size bounds and stays off the app's UI event loop.
    return await asyncio.to_thread(_decode, response)


def _finish(goal: str, key: str, error: str | None, media: tuple[str, bytes] | None):
    with _db() as db:
        db.execute("""UPDATE portfolio_cover_jobs SET status=?, error=?, mime=?, picture=?
                      WHERE goal_id=? AND id=? AND status='running'""",
                   ("succeeded" if media else "failed", error, *(media or (None, None)), goal, key))


def _begin(goal: str, key: str) -> bool:
    with _db() as db:
        return bool(db.execute("""UPDATE portfolio_cover_jobs SET status='running'
                                 WHERE goal_id=? AND id=? AND status='queued' AND started_at>?""",
                               (goal, key, time.time() - _LEASE)).rowcount)


async def run(goal: str, key: str, prompt: str, account: str):
    if not await asyncio.to_thread(_begin, goal, key):
        return
    error = None
    media = None
    try:
        if not enabled():
            raise store.PrepError("本机已关闭 AI 封面，未发出生成请求", 503)
        media = await asyncio.wait_for(_request(prompt, account, key), timeout=_RUN_TIMEOUT)
    except store.PrepError as exc:
        error = str(exc)
    except httpx.HTTPStatusError as exc:
        error = ("WorkBuddy 拒绝请求或已有额度不足。未买额度、未切换模型。"
                 if exc.response.status_code in {401, 402, 403, 429}
                 else "WorkBuddy 没有返回封面。未保存图片、未自动重试。")
    except (asyncio.TimeoutError, httpx.TimeoutException):
        error = "生成超时。若 WorkBuddy 已接单可能已计入额度，没有自动重试。"
    except (ValueError, httpx.HTTPError) as exc:
        logger.warning("Portfolio cover generation failed: %s", type(exc).__name__)
        error = "Magpie 没有返回可用封面，未自动重试。"
    await asyncio.to_thread(_finish, goal, key, error, media)


def schedule(goal: str, key: str, prompt: str, account: str):
    task = asyncio.create_task(run(goal, key, prompt, account))
    _live.add(task)

    def clear(finished):
        _live.discard(finished)
        if not finished.cancelled() and (failure := finished.exception()):
            logger.error("Portfolio cover job could not finish locally: %s", type(failure).__name__)

    task.add_done_callback(clear)
