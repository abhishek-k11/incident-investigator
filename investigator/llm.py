"""Connects to any LLM service that speaks the OpenAI API: OpenAI, Gemini, Groq,
OpenRouter, or a model on your own computer through Ollama. Set in .env."""

from __future__ import annotations

import os
from typing import Any

from dotenv import load_dotenv
from langchain_core.rate_limiters import InMemoryRateLimiter
from langchain_openai import ChatOpenAI

load_dotenv()


class Chat(ChatOpenAI):
    """ChatOpenAI that keeps provider data attached to tool calls. Gemini puts a thought
    signature there and rejects the next turn if it is not sent back."""

    def _create_chat_result(self, response: Any, generation_info: dict | None = None):
        result = super()._create_chat_result(response, generation_info)
        raw = response if isinstance(response, dict) else response.model_dump()
        for generation, choice in zip(result.generations, raw.get("choices") or [], strict=False):
            calls = (choice.get("message") or {}).get("tool_calls") or []
            extras = {c["id"]: c["extra_content"] for c in calls if c.get("extra_content")}
            if extras:
                generation.message.additional_kwargs["tool_call_extras"] = extras
        return result

    def _get_request_payload(self, input_: Any, *, stop: list[str] | None = None, **kwargs: Any) -> dict:
        payload = super()._get_request_payload(input_, stop=stop, **kwargs)
        extras: dict = {}
        for message in self._convert_input(input_).to_messages():
            extras |= message.additional_kwargs.get("tool_call_extras", {})
        for message in payload.get("messages", []):
            for call in message.get("tool_calls") or []:
                if call.get("id") in extras:
                    call["extra_content"] = extras[call["id"]]
        return payload


def configured() -> bool:
    return bool(os.getenv("LLM_MODEL") and os.getenv("LLM_API_KEY"))


def model_name() -> str:
    return os.getenv("LLM_MODEL", "")


def connect() -> Chat:
    if not configured():
        raise SystemExit("No LLM is set up. Copy .env.example to .env and fill in LLM_MODEL and LLM_API_KEY.")
    base_url = os.getenv("LLM_BASE_URL") or None
    # Small models sometimes think in circles. This limit ends such an answer, and the agent asks again.
    limit = int(os.getenv("LLM_MAX_OUTPUT_TOKENS") or 3000)
    # OpenAI wants the newer max_completion_tokens; other services, Ollama included, know max_tokens.
    output = {"extra_body": {"max_tokens": limit}} if base_url else {"max_tokens": limit}
    per_minute = float(os.getenv("LLM_REQUESTS_PER_MINUTE") or 0)  # stay under a free tier's limit
    pace = {"rate_limiter": InMemoryRateLimiter(requests_per_second=per_minute / 60, max_bucket_size=1)} if per_minute else {}
    return Chat(model=model_name(), api_key=os.environ["LLM_API_KEY"], base_url=base_url,
                temperature=float(os.getenv("LLM_TEMPERATURE") or 0), max_retries=int(os.getenv("LLM_MAX_RETRIES") or 3),
                timeout=float(os.getenv("LLM_TIMEOUT") or 300), **output, **pace)
