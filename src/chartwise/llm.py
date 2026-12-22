"""Language-model connection, free options only.

- OpenRouter free models (OPENROUTER_API_KEY), tried in order with LangChain fallbacks when one is rate-limited.
- Any OpenAI-compatible server (CHARTWISE_LLM_BASE_URL + CHARTWISE_LLM_MODEL), e.g. a local Ollama.
- Neither set: None, and the agent answers from the record with its offline composer.

The key is read from the environment only and never logged or echoed.
"""

from __future__ import annotations

import logging
import os
from typing import Any

log = logging.getLogger("chartwise.llm")

FREE_CHAIN = "nvidia/nemotron-3-ultra-550b-a55b:free,google/gemma-4-31b-it:free,z-ai/glm-5.3:free"


def chat_model() -> tuple[Any, str] | None:
    """Returns (runnable, label) or None. label names the model(s), never the key."""
    base = os.environ.get("CHARTWISE_LLM_BASE_URL")
    key = os.environ.get("OPENROUTER_API_KEY", "")
    if not base and not key.startswith("sk-or-"):
        return None  # offline: don't even import the model library (keeps serverless packages small)
    from langchain_openai import ChatOpenAI
    from pydantic import SecretStr

    if base:
        model = os.environ.get("CHARTWISE_LLM_MODEL", "llama3.1")
        return ChatOpenAI(
            base_url=base,
            api_key=SecretStr(os.environ.get("CHARTWISE_LLM_API_KEY", "local")),
            model=model,
            temperature=0,
            timeout=60,
            max_retries=1,
        ), f"local:{model}"
    names = [m.strip() for m in os.environ.get("CHARTWISE_FREE_MODELS", FREE_CHAIN).split(",") if m.strip()]
    names = [m for m in names if m.endswith(":free")]  # never a paid model by accident
    if not names:
        return None
    models = [
        ChatOpenAI(
            base_url="https://openrouter.ai/api/v1",
            api_key=SecretStr(key),
            model=m,
            temperature=0,
            timeout=45,
            max_retries=0,
            default_headers={"X-Title": "Chartwise demo"},
        )
        for m in names
    ]
    runnable = models[0].with_fallbacks(models[1:]) if len(models) > 1 else models[0]
    return runnable, "openrouter:" + names[0]
