"""The LLM client against a scripted fake provider: retired models, rejected hints, bad keys."""
from __future__ import annotations

import asyncio
import json
import sys
import types
from typing import Any, Callable

import pytest

from app.agent.llm import LLMClient, LLMError, model_unavailable, rank_models
from app.config import Settings
from tests.conftest import run

GROQ_MODELS = ["whisper-large-v3", "openai/gpt-oss-20b", "openai/gpt-oss-120b",
               "meta-llama/llama-prompt-guard-2-86m", "qwen/qwen3.8-27b", "canopylabs/orpheus-v1-english"]
ANSWER = {"risk_score": 55, "confidence": 0.8, "recommended_action": "SEND_WARNING", "rationale": "ok"}
NOT_FOUND = {"error": {"message": "The model `llama-3.3-70b-versatile` does not exist or you do not have access to it.",
                       "type": "invalid_request_error", "code": "model_not_found"}}


class _Response:
    def __init__(self, status: int, payload: Any) -> None:
        self.status_code = status
        self._payload = payload
        self.text = json.dumps(payload)

    def json(self) -> Any:
        return self._payload


def install_fake_httpx(monkeypatch: pytest.MonkeyPatch, handler: Callable[[str, str, dict, dict | None], tuple]) -> list:
    """Replace httpx with a provider that answers from `handler(method, url, headers, body)`."""
    calls: list[dict] = []

    class AsyncClient:
        def __init__(self, timeout: float | None = None) -> None:
            self.timeout = timeout

        async def post(self, url: str, headers: dict | None = None, json: dict | None = None) -> _Response:
            calls.append({"method": "POST", "url": url, "headers": headers or {}, "json": dict(json or {})})
            await asyncio.sleep(0.002)  # yield like a real network call, so concurrent callers interleave
            return _Response(*handler("POST", url, headers or {}, json))

        async def get(self, url: str, headers: dict | None = None) -> _Response:
            calls.append({"method": "GET", "url": url, "headers": headers or {}, "json": None})
            await asyncio.sleep(0.002)
            return _Response(*handler("GET", url, headers or {}, None))

        async def aclose(self) -> None:
            return None

    monkeypatch.setitem(sys.modules, "httpx", types.SimpleNamespace(AsyncClient=AsyncClient))
    return calls


def chat(content: str, **extra: Any) -> dict:
    return {"choices": [{"message": {"role": "assistant", "content": content, **extra}}]}


def test_default_models_are_current() -> None:
    assert LLMClient(Settings(groq_api_key="k")).model == "openai/gpt-oss-120b"
    assert LLMClient(Settings(gemini_api_key="k")).model == "gemini-3.5-flash-lite"
    assert LLMClient(Settings(anthropic_api_key="k")).model == "claude-haiku-5-5"


def test_retired_model_is_replaced_automatically(monkeypatch: pytest.MonkeyPatch) -> None:
    def provider(method: str, url: str, headers: dict, body: dict | None) -> tuple:
        assert headers["Authorization"] == "Bearer gsk_k"
        if method == "GET":
            assert url == "https://api.groq.com/openai/v1/models"
            return 200, {"object": "list", "data": [{"id": m, "active": True} for m in GROQ_MODELS]
                         + [{"id": "openai/gpt-oss-safeguard-20b", "active": True}, {"id": "old-model", "active": False}]}
        if body["model"] == "llama-3.3-70b-versatile":
            return 404, NOT_FOUND
        return 200, chat("```json\n" + json.dumps(ANSWER) + "\n```", reasoning="thinking...")

    calls = install_fake_httpx(monkeypatch, provider)
    client = LLMClient(Settings(groq_api_key="gsk_k", llm_model="llama-3.3-70b-versatile"))

    assert run(client.complete_json("system", "user")) == ANSWER
    assert client.model == "openai/gpt-oss-120b"  # the preferred replacement, not whisper or a guard model
    assert [(c["method"], (c["json"] or {}).get("model")) for c in calls] == [
        ("POST", "llama-3.3-70b-versatile"), ("GET", None), ("POST", "openai/gpt-oss-120b")]
    assert calls[-1]["json"]["reasoning_effort"] == "low" and "reasoning_effort" not in calls[0]["json"]

    assert run(client.complete_json("system", "user")) == ANSWER  # later calls go straight to the new model
    assert len(calls) == 4 and calls[-1]["json"]["model"] == "openai/gpt-oss-120b"
    assert client.describe()["model"] == "openai/gpt-oss-120b" and client.failures == 0


def test_keeps_trying_until_a_model_works(monkeypatch: pytest.MonkeyPatch) -> None:
    def provider(method: str, url: str, headers: dict, body: dict | None) -> tuple:
        if method == "GET":
            return 200, {"data": [{"id": m} for m in GROQ_MODELS]}
        if body["model"] in ("llama-3.3-70b-versatile", "openai/gpt-oss-120b"):
            return 403, {"error": {"message": f"The model `{body['model']}` is blocked at the project level."}}
        return 200, chat(json.dumps(ANSWER))

    calls = install_fake_httpx(monkeypatch, provider)
    client = LLMClient(Settings(groq_api_key="k", llm_model="llama-3.3-70b-versatile"))
    assert run(client.complete_json("s", "u")) == ANSWER
    assert client.model == "openai/gpt-oss-20b"
    assert sum(1 for c in calls if c["method"] == "GET") == 1  # the model list is fetched once


def test_no_usable_replacement_is_a_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def provider(method: str, url: str, headers: dict, body: dict | None) -> tuple:
        if method == "GET":
            return 200, {"data": [{"id": "whisper-large-v3"}, {"id": "meta-llama/llama-prompt-guard-2-86m"}]}
        return 404, NOT_FOUND

    install_fake_httpx(monkeypatch, provider)
    client = LLMClient(Settings(groq_api_key="k", llm_model="llama-3.3-70b-versatile"))
    with pytest.raises(LLMError, match="no replacement was found.*Set LLM_MODEL"):
        run(client.complete_json("s", "u"))
    assert client.failures == 1


def test_falls_back_to_the_built_in_list_when_models_cannot_be_listed(monkeypatch: pytest.MonkeyPatch) -> None:
    def provider(method: str, url: str, headers: dict, body: dict | None) -> tuple:
        if method == "GET":
            return 500, {"error": "boom"}
        if body["model"] == "retired-model":
            return 404, NOT_FOUND
        return 200, chat(json.dumps(ANSWER))

    install_fake_httpx(monkeypatch, provider)
    client = LLMClient(Settings(groq_api_key="k", llm_model="retired-model"))
    assert run(client.complete_json("s", "u")) == ANSWER and client.model == "openai/gpt-oss-120b"


def test_rejected_reasoning_hint_is_dropped_and_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    def provider(method: str, url: str, headers: dict, body: dict | None) -> tuple:
        if "reasoning_effort" in body:
            return 400, {"error": {"message": "property 'reasoning_effort' is unsupported"}}
        return 200, chat(json.dumps(ANSWER))

    calls = install_fake_httpx(monkeypatch, provider)
    client = LLMClient(Settings(groq_api_key="k"))
    assert run(client.complete_json("s", "u")) == ANSWER
    assert len(calls) == 2 and client.model == "openai/gpt-oss-120b"  # same model, plain request


def test_hint_rejection_that_mentions_the_model_does_not_trigger_a_model_switch(monkeypatch: pytest.MonkeyPatch) -> None:
    def provider(method: str, url: str, headers: dict, body: dict | None) -> tuple:
        if "reasoning_effort" in body:
            return 400, {"error": {"message": "`reasoning_effort` is not supported with this model"}}
        return 200, chat(json.dumps(ANSWER))

    calls = install_fake_httpx(monkeypatch, provider)
    client = LLMClient(Settings(groq_api_key="k"))
    assert run(client.complete_json("s", "u")) == ANSWER
    assert client.model == "openai/gpt-oss-120b" and all(c["method"] == "POST" for c in calls)


def test_concurrent_callers_switch_model_once(monkeypatch: pytest.MonkeyPatch) -> None:
    def provider(method: str, url: str, headers: dict, body: dict | None) -> tuple:
        if method == "GET":
            return 200, {"data": [{"id": m} for m in GROQ_MODELS]}
        if body["model"] == "llama-3.3-70b-versatile":
            return 404, NOT_FOUND
        return 200, chat(json.dumps(ANSWER))

    calls = install_fake_httpx(monkeypatch, provider)
    client = LLMClient(Settings(groq_api_key="k", llm_model="llama-3.3-70b-versatile"))

    async def burst() -> list:
        return await asyncio.gather(*(client.complete_json("s", "u") for _ in range(4)))

    assert run(burst()) == [ANSWER] * 4
    assert client.model == "openai/gpt-oss-120b" and client._tried == {"llama-3.3-70b-versatile"}
    assert sum(1 for c in calls if c["method"] == "GET") == 1


def test_bad_key_and_rate_limit_report_the_providers_words(monkeypatch: pytest.MonkeyPatch) -> None:
    replies = iter([(401, {"error": {"message": "Invalid API Key", "code": "invalid_api_key"}}),
                    (429, {"error": {"message": "Rate limit reached for model"}})])
    calls = install_fake_httpx(monkeypatch, lambda *_: next(replies))
    client = LLMClient(Settings(groq_api_key="wrong"))
    with pytest.raises(LLMError, match="HTTP 401 from groq.*Invalid API Key"):
        run(client.complete_json("s", "u"))
    with pytest.raises(LLMError, match="HTTP 429 from groq.*Rate limit"):
        run(client.complete_json("s", "u"))
    assert len(calls) == 2 and client.model == "openai/gpt-oss-120b"  # no model switching for these


def test_empty_or_non_json_reply_is_an_llm_error(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_httpx(monkeypatch, lambda *_: (200, chat(None, reasoning="ran out of tokens while thinking")))
    with pytest.raises(LLMError, match="no JSON object"):
        run(LLMClient(Settings(groq_api_key="k")).complete_json("s", "u"))


def test_anthropic_uses_the_messages_api(monkeypatch: pytest.MonkeyPatch) -> None:
    def provider(method: str, url: str, headers: dict, body: dict | None) -> tuple:
        assert url == "https://api.anthropic.com/v1/messages"
        assert headers["x-api-key"] == "sk-test" and headers["anthropic-version"] == "2023-06-01"
        assert body["system"] == "system" and body["messages"] == [{"role": "user", "content": "user"}]
        return 200, {"content": [{"type": "text", "text": json.dumps(ANSWER)}]}

    install_fake_httpx(monkeypatch, provider)
    client = LLMClient(Settings(anthropic_api_key="sk-test"))
    assert run(client.complete_json("system", "user")) == ANSWER


def test_gemini_model_ids_lose_their_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    def provider(method: str, url: str, headers: dict, body: dict | None) -> tuple:
        if method == "GET":
            return 200, {"data": [{"id": "models/gemini-3.8-flash"}, {"id": "models/gemini-embedding-001"}]}
        if body["model"] == "gemini-3.5-flash-lite":
            return 404, {"error": {"message": "models/gemini-3.5-flash-lite is not found"}}
        return 200, chat(json.dumps(ANSWER))

    install_fake_httpx(monkeypatch, provider)
    client = LLMClient(Settings(gemini_api_key="k"))
    assert run(client.complete_json("s", "u")) == ANSWER and client.model == "gemini-3.8-flash"


def test_model_ranking_and_unavailable_detection() -> None:
    fallbacks = ["openai/gpt-oss-120b", "openai/gpt-oss-20b"]
    assert rank_models(fallbacks, GROQ_MODELS, set()) == ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"]
    assert rank_models(fallbacks, GROQ_MODELS, {"openai/gpt-oss-120b"})[0] == "openai/gpt-oss-20b"
    assert rank_models(fallbacks, ["whisper-large-v3"], set()) == []

    assert model_unavailable(404, "") is True
    assert model_unavailable(400, '{"error":{"message":"The model `x` has been decommissioned"}}') is True
    assert model_unavailable(403, "The model `x` is blocked at the organization level") is True
    assert model_unavailable(400, "property 'reasoning_effort' is unsupported") is False
    assert model_unavailable(401, "Invalid API Key") is False
    assert model_unavailable(429, "Rate limit reached for model `x`") is False
