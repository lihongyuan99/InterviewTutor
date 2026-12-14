"""No-network contract tests for the explicitly gated provider-runner."""
import asyncio
import json

import httpx
import pytest

from scripts import eval_jd_workbuddy as wb


@pytest.fixture
def data():
    return wb.cases_and_bank()[0]


def test_stream_ignores_thinking_tool_and_blank_deltas_and_uses_reported_usage(data, monkeypatch):
    events = [
        {"type": "message_start", "message": {"model": wb.MODEL, "usage": {"input_tokens": 87, "cache_read_input_tokens": 0}}},
        {"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": "bad early clock"}},
        {"type": "content_block_delta", "delta": {"type": "input_json_delta", "partial_json": '{"tool":"not visible"}'}},
        {"type": "content_block_delta", "delta": {"type": "text_delta", "text": " {"}},
        {"type": "content_block_delta", "delta": {"type": "text_delta", "text": '"verdict":"direct","quote_ids":["E1"]}'}},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 17}},
        {"type": "message_stop"},
    ]
    observed_requests = []
    def mocked(req):
        body = json.loads(req.content)
        observed_requests.append(body)
        assert body["model"] == wb.MODEL and body["stream"] is True
        return httpx.Response(
            200, headers={"Content-Type": "text/event-stream"},
            content="".join("data: "+json.dumps(event)+"\n\n" for event in events).encode(),
        )
    marks = iter([123.0, 234.0])
    monkeypatch.setattr(wb, "ms", lambda _: next(marks))
    base = "http://127.0.0.1:9999"
    ledger, report = wb.Ledger(base), []
    async def run():
        async with httpx.AsyncClient(base_url=base, transport=httpx.MockTransport(mocked)) as client:
            await wb.offpath_one(client, ledger, data["d04"], report)
    asyncio.run(run())
    row = ledger.calls[0]
    assert row["client_first_meaningful_text_ms"] == 123 and row["client_total_ms"] == 234
    assert row["usage"] == {"input_tokens": 87, "output_tokens": 17, "cache_read_input_tokens": 0, "cache_creation_input_tokens": None}
    assert report[0]["quote_justifies_verdict"] and report[0]["verdict_correct"]
    human = json.loads(observed_requests[0]["messages"][0]["content"])
    assert set(human) == {"requirement", "resume_chunks"}
    assert "gold" not in str(human) and "bad early clock" not in str(report)


def test_closed_wire_model_guard_and_no_duplicate_or_gold(data):
    base = "http://127.0.0.1:9999"
    ledger = wb.Ledger(base)
    valid = {"model": wb.MODEL, "stream": True}
    okay = httpx.Request("POST", base + "/v1/messages")
    ledger.begin("d04", "prototype", valid, okay)
    with pytest.raises(wb.StopEval, match="duplicate"):
        ledger.begin("d04", "prototype", valid, okay)
    assert len(ledger.calls) == 1
    other = wb.Ledger(base)
    with pytest.raises(wb.StopEval, match="unexpected_requested_model"):
        other.begin("d04", "prototype", {**valid, "model": "auto"}, okay)
    assert other.calls == []
    payload = wb.chunked(data["h11"])
    assert wb.source_grade("none", [], payload, data["h11"]["gold"]["requirements"][0]) == (True, True)
    assert wb.source_grade("none", ["E1"], payload, data["h11"]["gold"]["requirements"][0]) == (True, False)


def test_current_jd_route_guard_accepts_only_exact_metadata_shape():
    meta = {"phase": "questions", "completed_steps": 1, "requirements_found": 2,
            "direct_resume_evidence": 1, "original_questions": 0}
    body = {"messages": [{"role": "user", "content": [{"type": "text", "text": json.dumps(meta)}]}]}
    assert wb.human_metadata(body) == meta
    body["messages"][0]["content"][0]["text"] = json.dumps({**meta, "resume": "fake"})
    with pytest.raises(ValueError):
        wb.human_metadata(body)
