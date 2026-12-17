"""Chat Completions providers: OpenAI-compatible servers (OpenAI, OpenRouter, vLLM, Ollama /v1) and Gemini."""
from __future__ import annotations

import json
import os
from typing import Any

import httpx

from ..util import ReviewLoopError
from .base import LLM, LLMResult, Tool, tool_result_text


class OpenAICompatLLM(LLM):
    name = "openai"
    supports_tools = True
    # Added to every max_tokens, for models whose hidden reasoning is spent from the same budget.
    thinking_headroom = 0

    def __init__(self, ws, db):
        super().__init__(ws, db)
        self.base_url = (self.cfg.get("base_url") or self._default_base_url()).rstrip("/")
        self.api_key = self._api_key()
        if not self.model_for():
            raise ReviewLoopError(f"llm.model wajib diisi di .reviewloop/config.yaml untuk llm.provider: {self.name}.")

    def _default_base_url(self) -> str:
        return os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1"

    def _api_key(self) -> str:
        return os.environ.get("OPENAI_API_KEY", "")  # optional: local servers need no key

    def _chat(self, *, model: str, max_tokens: int, messages: list[dict[str, Any]], **extra) -> tuple[dict, int, int]:
        """One request. Returns (choice, input tokens, output tokens)."""
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        r = httpx.post(f"{self.base_url}/chat/completions", headers=headers, timeout=180, json={
            "model": model, "max_tokens": max_tokens + self.thinking_headroom, "messages": messages, **extra})
        if r.is_error:
            raise ReviewLoopError(f"{self.name} API {r.status_code} (model {model}): {r.text[:500]}")
        data = r.json()
        usage = data.get("usage") or {}
        tin = usage.get("prompt_tokens") or 0
        # Some servers leave reasoning tokens out of completion_tokens but count them in total_tokens.
        tout = max(usage.get("completion_tokens") or 0, (usage.get("total_tokens") or 0) - tin)
        return data["choices"][0], tin, tout

    def _answer(self, choice: dict, model: str) -> str:
        text = choice["message"].get("content") or ""
        if not text.strip():
            # Callers read an empty answer as "no findings", so a cut-off reply must not pass as a clean review.
            raise ReviewLoopError(f"{self.name} ({model}) mengembalikan jawaban kosong "
                               f"(finish_reason: {choice.get('finish_reason')}). Coba naikkan llm.max_tokens.")
        return text

    @staticmethod
    def _messages(system: str, prompt: str, cache_prefix: str | None) -> list[dict[str, Any]]:
        return [{"role": "system", "content": f"{cache_prefix}\n\n{system}" if cache_prefix else system},
                {"role": "user", "content": prompt}]

    def _complete(self, *, task, system, prompt, model, max_tokens, cache_prefix, hints) -> LLMResult:
        choice, tin, tout = self._chat(model=model, max_tokens=max_tokens,
                                       messages=self._messages(system, prompt, cache_prefix))
        return LLMResult(text=self._answer(choice, model), input_tokens=tin, output_tokens=tout, model=model)

    def _run_agent(self, *, task, system, prompt, tools: list[Tool], model, max_tokens, max_steps,
                   cache_prefix) -> LLMResult:
        tool_map = {t.name: t for t in tools}
        tool_defs = [{"type": "function", "function": {"name": t.name, "description": t.description,
                                                       "parameters": t.input_schema}} for t in tools]
        messages = self._messages(system, prompt, cache_prefix)
        total_in = total_out = 0
        for step in range(max_steps + 1):
            choice, tin, tout = self._chat(model=model, max_tokens=max_tokens, messages=messages, tools=tool_defs,
                                           tool_choice="none" if step == max_steps else "auto")
            total_in += tin
            total_out += tout
            calls = choice["message"].get("tool_calls") or []
            if not calls:
                break
            # Echo the message untouched: Gemini rejects the next turn if its thought signatures are missing.
            messages.append(choice["message"])
            for call in calls:
                messages.append({"role": "tool", "tool_call_id": call["id"],
                                 "content": self._call_tool(tool_map, call["function"])})
            if step == max_steps - 1:
                messages.append({"role": "user",
                                 "content": "Batas langkah eksplorasi tercapai. Berikan jawaban akhir sekarang."})
        return LLMResult(text=self._answer(choice, model), input_tokens=total_in, output_tokens=total_out, model=model)

    @staticmethod
    def _call_tool(tool_map: dict[str, Tool], function: dict[str, Any]) -> str:
        tool = tool_map.get(function["name"])
        if not tool:
            return f"tool '{function['name']}' tidak ada"
        try:
            return tool_result_text(tool.fn(**json.loads(function.get("arguments") or "{}")))
        except Exception as e:  # tool errors go back to the model, not up the stack
            return f"error: {e}"


class GeminiLLM(OpenAICompatLLM):
    """Gemini through Google's OpenAI-compatible endpoint."""

    name = "gemini"
    default_model = "gemini-3.8-flash"
    default_fast_model = "gemini-3.5-flash-lite"
    thinking_headroom = 8192  # thinking cannot be turned off on Gemini 3+

    def _default_base_url(self) -> str:
        return "https://generativelanguage.googleapis.com/v1beta/openai"

    def _api_key(self) -> str:
        key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if not key:
            raise ReviewLoopError("GEMINI_API_KEY belum di-set. Isi di ~/.reviewloop/.env atau export, atau pakai llm.provider: offline.")
        return key
