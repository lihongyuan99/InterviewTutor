"""Provider/index errors must never look like successful refusal."""
import sqlite3
from types import SimpleNamespace

from requests.exceptions import ConnectionError

from scripts import eval_retrieval


def test_empty_and_unavailable_have_separate_denominators(monkeypatch, capsys):
    def retrieval(query, **_):
        if query == "provider":
            raise ConnectionError("sensitive diagnostics")
        if query == "broken index":
            raise sqlite3.OperationalError("private local path")
        if query == "misconfigured":
            raise RuntimeError("unclassified detail")
        if query == "false positive" or query == "positive":
            return [SimpleNamespace(question_id="existing", score=.91)]
        return []

    monkeypatch.setattr(eval_retrieval, "search", retrieval)
    examples = ("expected empty", "provider", "broken index", "misconfigured", "false positive", "positive")
    result = eval_retrieval.evaluate([
        {"id": str(i), "query": query, "relevant_ids": ["existing"] if query == "positive" else []}
        for i, query in enumerate(examples)
    ])
    assert [x["status"] for x in result["rows"]] == [
        "empty", "provider_error", "index_error", "unexpected_error", "retrieved", "retrieved"
    ]
    stats = result["summary"]
    assert stats["negative_blocked"] == 1 and stats["negative_queries"] == 5
    assert stats["negative_block_rate"] == 1 / 5 and stats["negative_block_rate_on_available"] == 1 / 2
    assert stats["negative_operational_errors"] == 3 and stats["hit@5"] == 1
    assert stats["operational_errors"] == {"provider_error": 1, "index_error": 1, "unexpected_error": 1}
    assert all(token not in str(result) for token in ("sensitive diagnostics", "private local path", "unclassified detail"))
    eval_retrieval.print_report(result)
    report = capsys.readouterr().out
    assert report.count("已拦截 ✓") == 1


def test_keywords_mode_really_uses_pinned_local_entrypoint(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("hybrid provider must not run in keywords mode")
    seen = []
    def locally(query, **kwargs):
        seen.append((query, kwargs))
        return []
    monkeypatch.setattr(eval_retrieval, "search", forbidden)
    monkeypatch.setattr(eval_retrieval, "search_keywords", locally)
    result = eval_retrieval.evaluate([{"id":"n","query":"synthetic absent"}], mode="keywords", snapshot_id="bundled")
    assert seen == [("synthetic absent", {"snapshot_id":"bundled", "limit":5, "threshold":0.0})]
    assert result["requested_snapshot"] == "bundled"
    assert result["summary"]["negative_block_rate"] == 1


def test_operational_error_emits_json_but_nonzero_exit(monkeypatch, capsys, tmp_path):
    import json
    import sys
    import pytest

    sample = tmp_path / "gold.json"
    sample.write_text('{"queries":[{"id":"n","query":"fixture"}]}')
    def unavailable(*args, **kwargs):
        raise ConnectionError("not included in output")
    monkeypatch.setattr(eval_retrieval, "search", unavailable)
    monkeypatch.setattr(sys, "argv", ["eval_retrieval.py", "--golden", str(sample), "--json"])
    with pytest.raises(SystemExit) as exit_code:
        eval_retrieval.main()
    result = json.loads(capsys.readouterr().out)
    assert exit_code.value.code == 2 and result["summary"]["negative_blocked"] == 0
    assert result["summary"]["negative_block_rate_on_available"] is None
