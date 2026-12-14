"""Store extracted text only; originals are never modified or retained."""

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
from uuid import uuid4

DB_PATH = Path(__file__).resolve().parents[2] / "memory" / "prep_workspace" / "workspace.sqlite3"
MAX_MATERIALS = 24
MAX_VERSIONS = 30


class PrepError(ValueError):
    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


@contextmanager
def connection():
    DB_PATH.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Create with restrictive permissions before SQLite can open the file.
    fd = os.open(DB_PATH, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    db = sqlite3.connect(DB_PATH, timeout=5)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA secure_delete=ON")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS materials (
                goal_id TEXT NOT NULL, id TEXT NOT NULL, kind TEXT NOT NULL, name TEXT NOT NULL,
                source TEXT NOT NULL, created_at TEXT NOT NULL, sections TEXT NOT NULL,
                PRIMARY KEY (goal_id, id)
            );
            CREATE TABLE IF NOT EXISTS packs (
                goal_id TEXT NOT NULL, id TEXT NOT NULL, version INTEGER NOT NULL,
                resume_id TEXT NOT NULL, jd_id TEXT NOT NULL, created_at TEXT NOT NULL,
                mode TEXT NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY (goal_id, id), UNIQUE (goal_id, version),
                FOREIGN KEY (goal_id, resume_id) REFERENCES materials(goal_id, id) ON DELETE CASCADE,
                FOREIGN KEY (goal_id, jd_id) REFERENCES materials(goal_id, id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS revisions (
                goal_id TEXT PRIMARY KEY, last_version INTEGER NOT NULL
            );
        """)
        with db:
            yield db
    finally:
        db.close()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def add_material(goal: str, kind: str, name: str, source: str, sections: list[dict]) -> dict:
    item = dict(id=uuid4().hex, kind=kind, name=name, source=source, created_at=_now())
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        count = db.execute("SELECT count(*) FROM materials WHERE goal_id=?", (goal,)).fetchone()[0]
        if count >= MAX_MATERIALS:
            raise PrepError("这个目标的材料已满，请先删除不用的材料", 409)
        db.execute("INSERT INTO materials VALUES (?, ?, ?, ?, ?, ?, ?)", (
            goal, item["id"], kind, name, source, item["created_at"],
            json.dumps(sections, ensure_ascii=False),
        ))
    return {**item, "status": "ready"}


def materials(goal: str) -> list[dict]:
    with connection() as db:
        rows = db.execute("""
            SELECT id, kind, name, source, created_at FROM materials
            WHERE goal_id=? ORDER BY rowid DESC
        """, (goal,)).fetchall()
    return [{**dict(r), "status": "ready"} for r in rows]


def get_material(goal: str, key: str) -> dict:
    with connection() as db:
        return material_in(db, goal, key)


def material_in(db: sqlite3.Connection, goal: str, key: str) -> dict:
    """Load one explicit selection within the caller's consistent transaction."""
    row = db.execute(
        "SELECT id, kind, name, source, created_at, sections FROM materials WHERE goal_id=? AND id=?",
        (goal, key),
    ).fetchone()
    if row is None:
        raise PrepError("当前目标中找不到这份材料", 404)
    return {**dict(row), "sections": json.loads(row["sections"]), "status": "ready"}


def delete_material(goal: str, key: str) -> dict:
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        count = db.execute(
            "SELECT COUNT(*) FROM packs WHERE goal_id=? AND (resume_id=? OR jd_id=?)", (goal, key, key),
        ).fetchone()[0]
        if not db.execute("DELETE FROM materials WHERE goal_id=? AND id=?", (goal, key)).rowcount:
            raise PrepError("当前目标中找不到这份材料", 404)
    return {"deleted": True, "deleted_versions": count}


def packs(goal: str) -> list[dict]:
    with connection() as db:
        rows = db.execute("""
            SELECT id, version, mode, created_at FROM packs WHERE goal_id=? ORDER BY version DESC
        """, (goal,)).fetchall()
    return [dict(row) for row in rows]


def get_pack(goal: str, key: str) -> dict:
    with connection() as db:
        row = db.execute("""
            SELECT id, version, resume_id, jd_id, mode, created_at, payload
            FROM packs WHERE goal_id=? AND id=?
        """, (goal, key)).fetchone()
    if row is None:
        raise PrepError("当前目标中找不到这个备战包版本", 404)
    return {**dict(row), "payload": json.loads(row["payload"])}


def save_pack(goal: str, resume: str, jd: str, mode: str, payload: dict) -> dict:
    key = uuid4().hex
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        total = db.execute("SELECT COUNT(*) FROM packs WHERE goal_id=?", (goal,)).fetchone()[0]
        if total >= MAX_VERSIONS:
            raise PrepError("这个目标的备战包历史已满，请先删除不用的版本", 409)
        try:
            db.execute("""
                INSERT INTO revisions VALUES (?, 1) ON CONFLICT(goal_id)
                DO UPDATE SET last_version=last_version+1
            """, (goal,))
            version = db.execute("SELECT last_version FROM revisions WHERE goal_id=?", (goal,)).fetchone()[0]
            db.execute("INSERT INTO packs VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (
                goal, key, version, resume, jd, _now(), mode, json.dumps(payload, ensure_ascii=False),
            ))
        except sqlite3.IntegrityError as exc:
            raise PrepError("引用的材料已变化，请重新选择", 409) from exc
    return get_pack(goal, key)


def delete_pack(goal: str, key: str) -> dict:
    with connection() as db:
        if not db.execute("DELETE FROM packs WHERE goal_id=? AND id=?", (goal, key)).rowcount:
            raise PrepError("当前目标中找不到这个备战包版本", 404)
    return {"deleted": True}
