"""Provider selection and the Chat Completions providers (OpenAI-compatible, Gemini), without network."""
import json

import httpx
import pytest

from reviewloop.db import get_db
from reviewloop.llm import get_llm
from reviewloop.llm.base import Tool


@pytest.fixture()
def api(monkeypatch):
    """Fake /chat/completions: pops queued responses and records requests."""
    for var in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY", "OPENAI_BASE_URL"):
        monkeypatch.delenv(var, raising=False)
    requests, replies = [], []

    def post(url, *, headers, json, timeout):
        requests.append({"url": url, "headers": headers, "body": _copy(json)})
        status, data = replies.pop(0)
        return httpx.Response(status, json=data, request=httpx.Request("POST", url))

    monkeypatch.setattr("reviewloop.llm.openai_provider.httpx.post", post)
    return requests, replies


def _copy(value):
    return json.loads(json.dumps(value))


def _reply(message, finish="stop", **usage):
    return 200, {"choices": [{"message": {"role": "assistant", **message}, "finish_reason": finish}],
                 "usage": usage or {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}}


def _tool_call(arguments='{"ref": "get_voucher"}'):
    return {"content": None, "tool_calls": [{
        "id": "c1", "type": "function", "function": {"name": "who_calls", "arguments": arguments},
        "extra_content": {"google": {"thought_signature": "SIG"}}}]}


def _llm(demo, **cfg):
    demo.config["llm"].update(cfg)
    return get_llm(demo, get_db(demo.db_path))


def _tool(seen):
    return Tool("who_calls", "x", {"type": "object", "properties": {"ref": {"type": "string"}}},
                lambda ref: seen.append(ref) or [{"id": "caller"}])


def test_gemini_works_with_only_provider_and_key(demo, api, monkeypatch):
    requests, replies = api
    monkeypatch.setenv("GEMINI_API_KEY", "g-key")
    llm = _llm(demo, provider="gemini")
    replies += [_reply({"content": "halo"}, prompt_tokens=10, completion_tokens=5, total_tokens=40), _reply({"content": "x"})]
    assert llm.complete("tldr", "sys", "prompt").text == "halo"
    assert llm.usage.output_tokens == 30  # includes thinking tokens
    llm.complete("summary", "sys", "prompt", fast=True, max_tokens=120)
    assert requests[0]["url"] == "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    assert requests[0]["headers"] == {"Authorization": "Bearer g-key"}
    assert [r["body"]["model"] for r in requests] == ["gemini-3.8-flash", "gemini-3.5-flash-lite"]
    assert requests[1]["body"]["max_tokens"] > 1000  # thinking must not eat a 120-token answer


def test_gemini_agent_loop_keeps_thought_signature(demo, api, monkeypatch):
    requests, replies = api
    monkeypatch.setenv("GEMINI_API_KEY", "g-key")
    llm = _llm(demo, provider="gemini")
    replies += [_reply(_tool_call(), "tool_calls"), _reply({"content": '{"findings": []}'})]
    seen = []
    res = llm.run_agent("skill:test", "sys", "prompt", [_tool(seen)])
    assert seen == ["get_voucher"] and res.text == '{"findings": []}' and res.input_tokens == 20
    assistant, result = requests[1]["body"]["messages"][-2:]
    assert assistant["tool_calls"][0]["extra_content"]["google"]["thought_signature"] == "SIG"
    assert result["role"] == "tool" and result["tool_call_id"] == "c1" and "caller" in result["content"]


def test_agent_loop_stops_at_step_limit_and_survives_bad_arguments(demo, api):
    requests, replies = api
    llm = _llm(demo, provider="openai", model="m", max_agent_steps=1)
    replies += [_reply(_tool_call("{rusak"), "tool_calls"), _reply({"content": "selesai"})]
    assert llm.run_agent("skill:test", "sys", "prompt", [_tool([])]).text == "selesai"
    assert requests[1]["body"]["tool_choice"] == "none"
    assert any(m["role"] == "tool" and m["content"].startswith("error:") for m in requests[1]["body"]["messages"])


def test_empty_answer_and_api_error_are_not_silent(demo, api):
    _, replies = api
    llm = _llm(demo, provider="openai", model="m")
    replies += [_reply({"content": ""}, "length"), (404, {"error": {"message": "model not found"}})]
    with pytest.raises(RuntimeError, match="length"):
        llm.complete("skill:x", "sys", "prompt")
    with pytest.raises(RuntimeError, match="model not found"):
        llm.complete("skill:x", "sys", "prompt")


@pytest.mark.parametrize("cfg, message", [
    ({"provider": "gemini"}, "GEMINI_API_KEY"),
    ({"provider": "openai"}, "llm.model"),
    ({"provider": "gemni"}, "gemni"),
])
def test_misconfiguration_is_reported(demo, api, cfg, message):
    with pytest.raises((RuntimeError, ValueError), match=message):
        _llm(demo, **cfg)
