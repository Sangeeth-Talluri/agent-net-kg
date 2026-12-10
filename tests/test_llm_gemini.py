"""Gemini LLM backend tests, against a fake HTTP transport.

No network, no key: the Gemini REST call is intercepted and the
recorded request is asserted on (URL, key header, prompt contents),
so the wiring is proven without a live model.
"""

import json

import pytest

import agent.llm as llm_mod
from agent.llm import summarize
from kg_builder.config import Config

_REPORT = {
    "symptom": "checkout latency",
    "service": "checkout",
    "hypotheses": ["link dx-ash-10g is down"],
    "recommended_action": "fail over to er-ash-10g",
}


class _FakeResponse:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status
        self.text = json.dumps(payload)

    def json(self):
        return self._payload


def _gemini_config(**overrides):
    kwargs = {
        "llm_provider": "gemini",
        "gemini_api_key": "fake-key-for-test",
        "gemini_model": "gemini-3.5-flash-lite",
    }
    kwargs.update(overrides)
    return Config(**kwargs)


def test_gemini_posts_prompt_and_returns_text(monkeypatch):
    seen = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        seen["url"] = url
        seen["headers"] = headers
        seen["body"] = json
        seen["timeout"] = timeout
        return _FakeResponse({
            "candidates": [{
                "content": {"parts": [
                    {"text": "Most likely cause: dx-ash-10g is down. "},
                    {"text": "Fail over to er-ash-10g."},
                ]},
            }],
        })

    monkeypatch.setattr(llm_mod.requests, "post", fake_post)
    result = summarize(_REPORT, _gemini_config())

    assert result == (
        "Most likely cause: dx-ash-10g is down. Fail over to er-ash-10g."
    )
    assert seen["url"] == (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        "gemini-3.5-flash-lite:generateContent"
    )
    assert seen["headers"]["x-goog-api-key"] == "fake-key-for-test"
    prompt = seen["body"]["contents"][0]["parts"][0]["text"]
    assert "checkout latency" in prompt
    assert "dx-ash-10g is down" in prompt
    assert "Do not invent facts" in prompt
    assert seen["timeout"] == 60


def test_gemini_uses_configured_model(monkeypatch):
    seen = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        seen["url"] = url
        return _FakeResponse({
            "candidates": [{"content": {"parts": [{"text": "ok"}]}}],
        })

    monkeypatch.setattr(llm_mod.requests, "post", fake_post)
    summarize(_REPORT, _gemini_config(gemini_model="gemini-2.5-flash"))
    assert "gemini-2.5-flash:generateContent" in seen["url"]


def test_gemini_missing_key_raises():
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        summarize(_REPORT, _gemini_config(gemini_api_key=""))


def test_gemini_http_error_raises(monkeypatch):
    def fake_post(url, headers=None, json=None, timeout=None):
        return _FakeResponse({"error": {"message": "bad key"}}, status=400)

    monkeypatch.setattr(llm_mod.requests, "post", fake_post)
    with pytest.raises(RuntimeError, match="HTTP 400"):
        summarize(_REPORT, _gemini_config())


def test_gemini_network_error_raises_cleanly(monkeypatch):
    import requests

    def fake_post(url, headers=None, json=None, timeout=None):
        raise requests.exceptions.ReadTimeout("timed out")

    monkeypatch.setattr(llm_mod.requests, "post", fake_post)
    with pytest.raises(RuntimeError, match="Gemini request failed"):
        summarize(_REPORT, _gemini_config())


def test_gemini_no_candidates_raises(monkeypatch):
    def fake_post(url, headers=None, json=None, timeout=None):
        return _FakeResponse({"candidates": []})

    monkeypatch.setattr(llm_mod.requests, "post", fake_post)
    with pytest.raises(RuntimeError, match="no candidates"):
        summarize(_REPORT, _gemini_config())


def test_gemini_empty_text_raises(monkeypatch):
    def fake_post(url, headers=None, json=None, timeout=None):
        return _FakeResponse({
            "candidates": [{"content": {"parts": [{"text": "  "}]}}],
        })

    monkeypatch.setattr(llm_mod.requests, "post", fake_post)
    with pytest.raises(RuntimeError, match="empty response"):
        summarize(_REPORT, _gemini_config())


def test_unknown_provider_raises():
    with pytest.raises(RuntimeError, match="Unknown LLM_PROVIDER"):
        summarize(_REPORT, Config(llm_provider="openai"))


def test_replicate_still_needs_its_token():
    with pytest.raises(RuntimeError, match="REPLICATE_API_TOKEN"):
        summarize(_REPORT, Config(llm_provider="replicate"))


def test_config_reads_gemini_env(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "env-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-pro")
    config = Config.from_env()
    assert config.llm_provider == "gemini"
    assert config.gemini_api_key == "env-key"
    assert config.gemini_model == "gemini-2.5-pro"


def test_config_falls_back_to_google_api_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("GOOGLE_API_KEY", "google-key")
    assert Config.from_env().gemini_api_key == "google-key"
