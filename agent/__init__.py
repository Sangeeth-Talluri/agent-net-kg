"""Troubleshooting agent: symptom -> service -> dependency -> network
path -> root cause. Rule-based by default (no LLM, no credentials);
use ``--llm`` to add an LLM summary on top (Replicate by default,
Gemini with ``LLM_PROVIDER=gemini``).
"""

__version__ = "0.2.0"
