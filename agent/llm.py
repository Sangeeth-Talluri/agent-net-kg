"""Optional LLM layer (Replicate or Gemini).

The rule-based agent in ``troubleshoot.py`` works without any model:
every conclusion cites graph rows. This module only adds a
natural-language summary of the same evidence, using a hosted model.

``LLM_PROVIDER`` picks the backend (``replicate`` or ``gemini``;
default ``replicate``). Replicate needs ``REPLICATE_API_TOKEN`` (model
overridable with ``REPLICATE_MODEL``). Gemini needs ``GEMINI_API_KEY``
(or ``GOOGLE_API_KEY``) and is called over the REST API directly — no
extra dependency beyond ``requests`` — with the model overridable via
``GEMINI_MODEL`` (default ``gemini-3.5-flash-lite``).
"""

from __future__ import annotations

import json

import requests

from kg_builder.config import Config

_GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta/models"


def _prompt(report: dict) -> str:
    return (
        "You are a network troubleshooting assistant. Below is the evidence "
        "a knowledge-graph agent gathered for a symptom. Write a short "
        "summary: most likely root cause, the evidence for it, and the "
        "recommended action. Do not invent facts beyond the evidence.\n\n"
        f"Evidence:\n{json.dumps(report, indent=2, default=str)}"
    )


def _summarize_replicate(report: dict, config: Config) -> str:
    if not config.replicate_api_token:
        raise RuntimeError(
            "LLM summary needs REPLICATE_API_TOKEN set in the environment"
        )
    try:
        import replicate
    except ImportError as exc:  # pragma: no cover - optional dep
        raise RuntimeError(
            "LLM summary needs the llm extra: pip install -e '.[llm]'"
        ) from exc

    output = replicate.run(
        config.replicate_model,
        input={"prompt": _prompt(report), "max_new_tokens": 500},
    )
    if isinstance(output, str):
        return output
    return "".join(str(chunk) for chunk in output)


def _summarize_gemini(report: dict, config: Config) -> str:
    if not config.gemini_api_key:
        raise RuntimeError(
            "LLM summary needs GEMINI_API_KEY (or GOOGLE_API_KEY) "
            "set in the environment"
        )
    url = f"{_GEMINI_BASE}/{config.gemini_model}:generateContent"
    try:
        response = requests.post(
            url,
            headers={
                "x-goog-api-key": config.gemini_api_key,
                "Content-Type": "application/json",
            },
            json={"contents": [{"parts": [{"text": _prompt(report)}]}]},
            timeout=60,
        )
    except requests.RequestException as exc:
        raise RuntimeError(f"Gemini request failed: {exc}") from exc
    if response.status_code != 200:
        raise RuntimeError(
            "Gemini API error "
            f"(HTTP {response.status_code}): {response.text[:200]}"
        )
    data = response.json()
    candidates = data.get("candidates") or []
    if not candidates:
        raise RuntimeError(
            f"Gemini returned no candidates: {json.dumps(data)[:200]}"
        )
    parts = (candidates[0].get("content") or {}).get("parts") or []
    text = "".join(part.get("text", "") for part in parts).strip()
    if not text:
        raise RuntimeError(
            f"Gemini returned an empty response: {json.dumps(data)[:200]}"
        )
    return text


def summarize(report: dict, config: Config) -> str:
    provider = (config.llm_provider or "replicate").lower()
    if provider == "replicate":
        return _summarize_replicate(report, config)
    if provider == "gemini":
        return _summarize_gemini(report, config)
    raise RuntimeError(
        f"Unknown LLM_PROVIDER {provider!r}: use 'replicate' or 'gemini'"
    )
