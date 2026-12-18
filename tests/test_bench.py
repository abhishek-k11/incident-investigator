import httpx
from openai import APITimeoutError

from investigator import bench, llm
from investigator.scenarios import SCENARIOS


class Slow:
    def bind_tools(self, *_, **__):
        return self

    def bind(self, **__):
        return self

    def invoke(self, *_):
        raise APITimeoutError(httpx.Request("POST", "http://model"))


def test_a_model_that_times_out_is_a_miss_not_a_crash(monkeypatch):
    monkeypatch.setattr(llm, "connect", Slow)
    result = bench.run_one("llm", SCENARIOS["prov-a"])
    assert not result["cause"] and result["report"] is None


def test_baselines_score_as_documented():
    runs = [bench.run_one("rules", s) for s in SCENARIOS.values() if s.split == "dev"]
    assert bench.summary(runs)["cause"] == 13


def test_gemini_thought_signatures_are_sent_back(monkeypatch):
    import json

    from langchain_core.messages import AIMessage, ToolMessage

    monkeypatch.setenv("LLM_BASE_URL", "http://x/v1")
    monkeypatch.setenv("LLM_MODEL", "m")
    monkeypatch.setenv("LLM_API_KEY", "k")
    chat = llm.connect()
    reply = {"id": "1", "object": "chat.completion", "created": 1, "model": "m", "choices": [{"index": 0, "finish_reason": "tool_calls",
             "message": {"role": "assistant", "content": None, "tool_calls": [{"id": "c1", "type": "function",
                         "function": {"name": "list_changes", "arguments": "{}"}, "extra_content": {"google": {"thought_signature": "S"}}}]}}]}
    message: AIMessage = chat._create_chat_result(reply).generations[0].message
    payload = chat._get_request_payload(["hi", message, ToolMessage("ok", tool_call_id="c1")])
    sent = next(m for m in payload["messages"] if m["role"] == "assistant")
    assert json.dumps(sent["tool_calls"][0]["extra_content"]) == '{"google": {"thought_signature": "S"}}'
