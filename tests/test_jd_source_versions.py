"""Real disposable SQLite files; no caller data, provider, or real snapshot touched."""

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from types import SimpleNamespace

import pytest

from app.knowledge.snapshot import KnowledgeSnapshot, KnowledgeSnapshotManager
from app.prep import source_versions as source, store


def _bank(manager, tag, phrase):
    release = manager.releases_dir / tag
    (release / "source").mkdir(parents=True)
    (release / "manifest.json").write_text("{}", encoding="utf-8")
    with closing(sqlite3.connect(release / "knowledge.db")) as db, db:
        db.execute("CREATE TABLE synthetic (qid TEXT)")
        db.execute("INSERT INTO synthetic VALUES (?)", (phrase,))
    return release / "knowledge.db"


@pytest.fixture
def banks(tmp_path, monkeypatch):
    manager = KnowledgeSnapshotManager(runtime_dir=tmp_path / "isolated")
    one = _bank(manager, "run-alpha", "Python one")
    two = _bank(manager, "run-bravo", "Python two")
    manager.activate("run-alpha")
    monkeypatch.setattr(source, "snapshot_manager", manager)
    return manager, one, two


def test_pinned_generation_never_uses_active_replacement(banks):
    manager, old, new = banks
    pinned, original = source.get_frozen_snapshot()
    assert pinned.snapshot_id == "run-alpha"
    assert original == hashlib.sha256(old.read_bytes()).hexdigest()
    manager.activate("run-bravo")
    assert source.get_frozen_snapshot()[0].db_path == new
    assert source.get_frozen_snapshot("run-alpha")[1] == original
    old.unlink()
    with pytest.raises(store.PrepError) as error:
        source.get_frozen_snapshot("run-alpha")
    assert error.value.status == 409 and str(old) not in str(error.value)


def test_snapshot_rejects_live_sqlite_wal_and_ignores_no_versioned_text(banks):
    _, path, _ = banks
    expected = source.get_frozen_snapshot("run-alpha")[1]
    with closing(sqlite3.connect(path)) as writer:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("INSERT INTO synthetic VALUES ('WAL_ONLY_SENTINEL')")
        writer.commit()
        assert Path(str(path) + "-wal").stat().st_size > 0
        # SQLite's ordinary read-only view sees changes that have never made it
        # into the frozen main file; the helper must refuse to attest to that.
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as reader:
            assert ("WAL_ONLY_SENTINEL",) in reader.execute("SELECT qid FROM synthetic").fetchall()
        with pytest.raises(store.PrepError) as error:
            source.get_frozen_snapshot("run-alpha")
        assert error.value.status == 409
    assert source.get_frozen_snapshot("run-alpha")[1] != expected


def test_detects_same_size_replacement_with_mtime_restored_and_no_link_following(banks):
    _, old, new = banks
    before = source.get_frozen_snapshot("run-alpha")[1]
    t = old.stat()
    replacement = old.with_name("same-size-replacement.db")
    replacement.write_bytes(new.read_bytes())
    assert replacement.stat().st_size == t.st_size
    os.utime(replacement, ns=(t.st_atime_ns, t.st_mtime_ns))
    os.replace(replacement, old)
    assert source.get_frozen_snapshot("run-alpha")[1] != before
    old.unlink()
    old.symlink_to(new)
    with pytest.raises(store.PrepError) as err:
        source.get_frozen_snapshot("run-alpha")
    assert err.value.status == 409


def test_resolver_cannot_secretly_substitute_another_release(tmp_path, monkeypatch):
    manager = SimpleNamespace(resolve=lambda _: KnowledgeSnapshot("bundled", tmp_path / "never-opened", tmp_path, {}))
    monkeypatch.setattr(source, "snapshot_manager", manager)
    for key in ("absent", ".", ".."):
        with pytest.raises(store.PrepError) as err:
            source.get_frozen_snapshot(key)
        assert err.value.status == 409


def test_compatibility_and_safe_receipt_projection():
    docs = ({"kind": "resume", "id": "a" * 32, "sections": [{"location": "/Users/fake/private.pdf", "text": "PRIVATE RESUME"}]},
            {"kind": "jd", "id": "b" * 32, "sections": [{"location": "first", "text": "PRIVATE JD"}]})
    material_rev = source.stamp_materials(docs)
    assert material_rev == hashlib.sha256(
        json.dumps(docs, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    assert source.stamp_materials(tuple(reversed(docs))) != material_rev
    run = {"id": "c" * 32, "resume_id": docs[0]["id"], "jd_id": docs[1]["id"],
           "materials_revision": material_rev, "snapshot_id": "run-alpha", "snapshot_revision": "d" * 64}
    evidence = [{"id": "J1", "requirement": {"section_index": 1, "chunk_index": 0, "text": "PRIVATE JD"},
                 "evidence": {"id": "R1", "section_index": 2, "chunk_index": 3, "text": "PRIVATE RESUME",
                              "location": "/Users/fake/private.pdf"}}]
    questions = {"items": [{"question_id": "engineering-解释并发-01234567", "snapshot_id": "run-alpha", "question": "FULL BODY", "source_file": "/etc/hidden"},
                           {"question_id": "new", "snapshot_id": "run-new"},
                           {"question_id": "../../hidden", "snapshot_id": "run-alpha"}]}
    receipt = source.source_receipt(run, evidence, questions)
    assert receipt["materials"]["sources"]["resume"] == {
        "id": docs[0]["id"], "citations": [{"ref": "R1", "section": 3, "segment": 4}],
    }
    assert receipt["knowledge"]["question_ids"] == ["engineering-解释并发-01234567"]
    assert all(text not in str(receipt) for text in ("PRIVATE", "/Users", "/etc", "FULL BODY", material_rev, "d" * 64, "run-new"))
    assert source.source_receipt(run, evidence, None).keys() == {"materials"}
    assert source.source_receipt(run, None, None) == {}
    assert source.source_receipt(run, None, {"items": []})["knowledge"]["question_ids"] == []
    assert source.source_receipt({**run, "id": "e" * 32}, evidence, questions) != receipt
