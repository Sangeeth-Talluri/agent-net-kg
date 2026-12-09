"""Optional LLM layer (Replicate).

The rule-based agent in ``troubleshoot.py`` works without any model:
every conclusion cites graph rows. This module only adds a
natural-language summary of the same evidence, using a Replicate-hosted
open model. Needs ``REPLICATE_API_TOKEN``; the model is overridable
with ``REPLICATE_MODEL``.
"""

from __future__ import annotations

import json

from kg_builder.config import Config


def summarize(report: dict, config: Config) -> str:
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

    prompt = (
        "You are a network troubleshooting assistant. Below is the evidence "
        "a knowledge-graph agent gathered for a symptom. Write a short "
        "summary: most likely root cause, the evidence for it, and the "
        "recommended action. Do not invent facts beyond the evidence.\n\n"
        f"Evidence:\n{json.dumps(report, indent=2, default=str)}"
    )
    output = replicate.run(
        config.replicate_model,
        input={"prompt": prompt, "max_new_tokens": 500},
    )
    if isinstance(output, str):
        return output
    return "".join(str(chunk) for chunk in output)
