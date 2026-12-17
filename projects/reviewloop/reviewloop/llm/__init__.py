from __future__ import annotations

from ..util import ReviewLoopError
from .base import LLM, LLMResult, Tool, UNTRUSTED_RULE  # noqa: F401


def get_llm(ws, db) -> LLM:
    provider = (ws.get("llm.provider") or "anthropic").lower()
    if provider == "offline":
        from .offline import OfflineLLM

        return OfflineLLM(ws, db)
    if provider in ("openai", "openai-compatible", "ollama", "vllm"):
        from .openai_provider import OpenAICompatLLM

        return OpenAICompatLLM(ws, db)
    if provider == "gemini":
        from .openai_provider import GeminiLLM

        return GeminiLLM(ws, db)
    if provider == "anthropic":
        from .anthropic_provider import AnthropicLLM

        return AnthropicLLM(ws, db)
    raise ReviewLoopError(f"llm.provider '{provider}' tidak dikenal. Pilihan: anthropic, gemini, openai, offline.")
