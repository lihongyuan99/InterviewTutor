import asyncio
import json

import httpx
import pytest
from langchain_core.messages import HumanMessage, SystemMessage
from scripts.rag_eval_transport import MODEL, ReplayBackend, WorkBuddyBackend, observe_events

MS = [SystemMessage(content="### [1] 面试题：机制？\n专家回答：蓝色分桶是唯一事实。\n维度：测试｜来源：合成"), HumanMessage(content="机制？")]


@pytest.mark.parametrize("terminal", ["received", "timeout", "eof", "provider_stream_error", "cancelled"])
def test_observer_first_visible_and_terminal(terminal):
    async def run():
        t = [0]
        async def events():
            for i, row in enumerate([
                {"type": "stage", "content": "搜索"},
                {"type": "token", "content": "<thi"},
                {"type": "token", "content": "nk>内部</think>..."},
                {"type": "token", "content": "   "},
                {"type": "token", "content": "可见文字"},
            ], 1):
                t[0] = i / 1000
                yield row
            if terminal == "received":
                yield {"type":"done", "citations":[{"id":"q1"}], "usage":{"input_tokens":0}, "finish_reason":"end_turn"}
            elif terminal == "timeout":
                await asyncio.sleep(1)
            elif terminal == "provider_stream_error":
                yield {"type":"error", "message":"private"}
            elif terminal == "cancelled":
                yield {"type":"cancelled"}
        out = await observe_events(events(), timeout_s=.01, clock=lambda:t[0])
        assert out.status == terminal and out.first_visible_ms == 5
        assert "内部" not in out.visible_text
        assert out.partial is (terminal != "received")
        if terminal == "received":
            assert out.final["citations"] == [{"id":"q1"}]
            assert out.usage["input_tokens"] == 0 and out.usage["output_tokens"] is None
            assert out.finish_reason == "end_turn"
    asyncio.run(run())


def test_replay_extracts_only_system_source_not_human_pretend_source():
    async def run():
        replay = ReplayBackend()
        out = await observe_events(replay.generate(MS))
        assert out.status == "received" and "蓝色分桶是唯一事实。 [1]" in out.visible_text
        empty = await observe_events(replay.generate([HumanMessage(content=MS[0].content)]))
        assert empty.visible_text == "题库证据不足。"
    asyncio.run(run())


@pytest.mark.parametrize("scenario", ["ok", "wrong_model", "redirect", "eof", "quota"])
def test_mocked_workbuddy_no_redirect_retry_or_network(scenario):
    calls = []
    async def respond(req):
        calls.append(req)
        assert (req.url.host, req.url.port) == ("127.0.0.1",3425)
        if req.url.path == "/api/hello":
            if scenario == "redirect":
                return httpx.Response(307, headers={"location":"https://not-allowed.invalid/"})
            return httpx.Response(200,json={"name":"magpie"})
        if req.url.path == "/v1/models":
            return httpx.Response(200,json={"data":[{"id":MODEL,"owned_by":"workbuddy"}]})
        assert req.url.path == "/v1/messages"
        body = json.loads(req.content)
        assert body["model"] == MODEL and body["stream"] and body["max_tokens"] == 512
        assert body["system"] == MS[0].content and req.headers["x-api-key"]=="magpie-interviewtutor"
        if scenario == "quota":
            return httpx.Response(429)
        rows = [
            {"type":"message_start","message":{"model":"wrong" if scenario=="wrong_model" else MODEL,"usage":{"input_tokens":0,"cache_read_input_tokens":0}}},
            {"type":"content_block_delta","delta":{"type":"thinking_delta","thinking":"private"}},
            {"type":"content_block_delta","delta":{"type":"text_delta","text":"结论"}},
            {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":2}},
        ]
        if scenario != "eof":
            rows.append({"type":"message_stop"})
        return httpx.Response(200,headers={"content-type":"text/event-stream"},text="".join("data: "+json.dumps(r)+"\n\n" for r in rows))
    async def run():
        with pytest.raises(ValueError):
            WorkBuddyBackend(allow_live=False, synthetic_only=True, transport=httpx.MockTransport(respond))
        backend = WorkBuddyBackend(allow_live=True,synthetic_only=True,max_requests=1,transport=httpx.MockTransport(respond))
        out = await observe_events(backend.astream(MS),backend=backend)
        expected = {"ok":"received","wrong_model":"unexpected_returned_model","redirect":"magpie_identity_unavailable","eof":"eof","quota":"quota_or_rate_limit"}
        assert out.status == expected[scenario]
        if scenario=="ok":
            assert out.visible_text == "结论" and out.finish_reason == "end_turn"
            assert out.usage == {"input_tokens":0,"output_tokens":2,"cache_read_input_tokens":0,"cache_creation_input_tokens":None}
        if scenario=="eof":
            assert out.partial
        out2 = await observe_events(backend.generate(MS),backend=backend)
        assert out2.status == ("hard_request_ceiling" if scenario=="ok" else expected[scenario])
        assert len(calls)== (1 if scenario=="redirect" else 3)
    asyncio.run(run())


def test_hard_ceiling_shared_across_arms_and_zero_call_not_inheriting_usage():
    count = [0]
    async def mock(req):
        if req.url.path == "/api/hello":
            return httpx.Response(200, json={"name":"magpie"})
        if req.url.path == "/v1/models":
            return httpx.Response(200, json={"data":[{"id":MODEL, "owned_by":"workbuddy"}]})
        count[0] += 1
        rows = [
            {"type":"message_start", "message":{"model":MODEL,"usage":{"input_tokens":3}}},
            {"type":"content_block_delta","delta":{"type":"text_delta","text":"可见事实"}},
            {"type":"message_stop"},
        ]
        return httpx.Response(200, headers={"content-type": "text/event-stream"},
                              text="".join("data: "+json.dumps(r)+"\n\n" for r in rows))
    async def run():
        with pytest.raises(ValueError):
            WorkBuddyBackend(allow_live=True, synthetic_only=True, max_requests=13, transport=httpx.MockTransport(mock))
        backend = WorkBuddyBackend(allow_live=True, synthetic_only=True, transport=httpx.MockTransport(mock))
        for _arm in ["off", "hybrid", "oracle"]:
            for _ in range(4):
                o = await observe_events(backend.astream(MS), backend=backend)
                assert o.status == "received" and o.usage["input_tokens"] == 3
                assert 0 <= o.provider_first_visible_ms <= o.provider_total_ms
            async def no_call():
                yield {"type":"done", "answer":"引用已结束"}
            absent = await observe_events(no_call(), backend=backend)
            assert absent.usage["input_tokens"] is absent.provider_total_ms is absent.first_visible_ms is None
        assert (await observe_events(backend.astream(MS), backend=backend)).status == "hard_request_ceiling"
        assert count[0] == backend.request_count == 12
    asyncio.run(run())


def test_external_cancellation_closes_iterator_without_faking_received():
    async def run():
        closed = asyncio.Event()
        started = asyncio.Event()
        async def events():
            try:
                yield {"type":"token","content":"只完成了一部分"}
                started.set()
                await asyncio.sleep(10)
            finally:
                closed.set()
        task = asyncio.create_task(observe_events(events()))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert closed.is_set()
    asyncio.run(run())
