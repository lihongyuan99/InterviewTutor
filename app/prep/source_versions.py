"""Version evidence for the three selected, local JD prep inputs only."""

from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import stat

from app.knowledge.snapshot import KnowledgeSnapshot, snapshot_manager
from app.prep import store

_MAX_BANK_BYTES = 128 * 1024 * 1024
_SNAPSHOT_ID = re.compile(r"[A-Za-z0-9._-]{1,128}")
_MATERIAL_ID = re.compile(r"[0-9a-f]{32}")
# The shipped bank's stable slugs intentionally retain Unicode letters, for
# example “engineering-解释并发-01234567”. Do not turn valid IDs into omissions.
_QUESTION_ID = re.compile(r"[\w-]{1,160}")
_VERSION = re.compile(r"[0-9a-f]{64}")


def _sha_json(value) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def stamp_materials(ordered_pair) -> str:
    """Use the previously stored digest format; DB rows are already goal-scoped."""
    return _sha_json(ordered_pair)


def _sidecars_clean(path: Path) -> None:
    for suffix in ("-wal", "-journal"):
        try:
            sidecar = Path(str(path) + suffix).lstat()
        except FileNotFoundError:
            continue
        # WAL/journal data is not covered by the DB file digest. A nonempty
        # sidecar indicates this is not an immutably published snapshot.
        if not stat.S_ISREG(sidecar.st_mode) or sidecar.st_size:
            raise OSError("snapshot has uncheckpointed data")


def _stat_stamp(info: os.stat_result) -> tuple[int, int, int, int, int]:
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= _MAX_BANK_BYTES:
        raise OSError("snapshot must be a bounded regular DB file")
    return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size


def _file_stat(path: Path) -> tuple[int, int, int, int, int]:
    return _stat_stamp(path.lstat())


@lru_cache(maxsize=12)
def _file_revision(path: Path, stamp: tuple[int, int, int, int, int]) -> str:
    checksum = hashlib.sha256()
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if _stat_stamp(os.fstat(stream.fileno())) != stamp:
            raise OSError("snapshot replaced before read")
        remaining = stamp[-1]
        while remaining:
            chunk = stream.read(min(remaining, 1024 * 1024))
            if not chunk:
                raise OSError("snapshot truncated during validation")
            checksum.update(chunk)
            remaining -= len(chunk)
        if stream.read(1) or _stat_stamp(os.fstat(stream.fileno())) != stamp or _file_stat(path) != stamp:
            raise OSError("snapshot changed during validation")
    return checksum.hexdigest()


def get_frozen_snapshot(snapshot_id: str | None = None) -> tuple[KnowledgeSnapshot, str]:
    """Resolve the immutable file explicitly; an old ID may not fall back to active."""
    try:
        if snapshot_id is not None and (not _SNAPSHOT_ID.fullmatch(snapshot_id) or snapshot_id in {".", ".."}):
            raise ValueError("invalid snapshot ID")
        snapshot = snapshot_manager.resolve(snapshot_id)
        if snapshot_id is not None and snapshot.snapshot_id != snapshot_id:
            raise ValueError("snapshot resolver substituted another release")
        candidate = Path(snapshot.db_path)
        if candidate.is_symlink():
            raise OSError("snapshot DB is linked")
        path = candidate.resolve(strict=True)
        _sidecars_clean(path)
        generation = _file_stat(path)
        revision = _file_revision(path, generation)
        _sidecars_clean(path)
        if generation != _file_stat(path):
            raise OSError("snapshot validation raced with another writer")
        return snapshot, revision
    except (TypeError, ValueError, OSError) as exc:
        raise store.PrepError(
            "固定题库版本已不可用或正在变更。请重新开始，本次不会改用其他版本。"
            if snapshot_id is not None else "本机题库暂无稳定版本，未开始备战。",
            409 if snapshot_id is not None else 503,
        ) from exc


def _short_version(run_id: str, digest: str, kind: str) -> str | None:
    if not isinstance(digest, str) or not _VERSION.fullmatch(digest):
        return None
    # The receipt is not a publishable hash of personal file contents. Scope
    # the opaque display token to this run, not to a stable cross-goal ID.
    return _sha_json(["jd-source-receipt-v1", run_id, kind, digest])[:16]


def _location(reference, row, prefix: str) -> dict | None:
    if not isinstance(reference, str) or not re.fullmatch(prefix + r"[1-6]", reference):
        return None
    if not isinstance(row, dict):
        return None
    section, chunk = row.get("section_index"), row.get("chunk_index")
    if type(section) is not int or type(chunk) is not int or not (0 <= section <= 100_000 and 0 <= chunk <= 100_000):
        return None
    end = row.get("end_chunk_index")
    return {"ref": reference, "section": section + 1, "segment": chunk + 1,
            **({"end_segment": end + 1} if prefix == "R" and type(end) is int and end == chunk + 1 else {})}


def source_receipt(run, evidence: list[dict] | None, questions: list[dict] | dict | None) -> dict:
    """Project completed tool artifacts to an allow-listed receipt. No excerpts, names or paths."""
    out: dict = {}
    if evidence is not None:
        scope_version = _short_version(run["id"], run["materials_revision"], "selected-materials")
        sources = {}
        for kind, prefix in (("resume", "R"), ("jd", "J")):
            key = run[kind + "_id"]
            if not isinstance(key, str) or not _MATERIAL_ID.fullmatch(key):
                continue
            references = []
            for row in evidence[:6]:
                if not isinstance(row, dict):
                    continue
                detail = row.get("requirement" if kind == "jd" else "evidence")
                ref = row.get("id") if kind == "jd" else detail.get("id") if isinstance(detail, dict) else None
                location = _location(ref, detail, prefix)
                if location and location not in references:
                    references.append(location)
            sources[kind] = {"id": key, "citations": references}
        if scope_version and sources:
            out["materials"] = {"input_version": scope_version, "sources": sources}
    if questions is not None:
        items = questions.get("items") if isinstance(questions, dict) else questions
        snapshot = run["snapshot_id"]
        version = _short_version(run["id"], run["snapshot_revision"], "frozen-question-bank")
        if isinstance(items, list) and isinstance(snapshot, str) and _SNAPSHOT_ID.fullmatch(snapshot) and version:
            ids = []
            for row in items[:3]:
                if not isinstance(row, dict):
                    continue
                key = row.get("question_id")
                if row.get("snapshot_id") == snapshot and isinstance(key, str) and _QUESTION_ID.fullmatch(key) and key not in ids:
                    ids.append(key)
            out["knowledge"] = {"snapshot_id": snapshot, "snapshot_version": version, "question_ids": ids}
    return out
