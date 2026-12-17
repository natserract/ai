"""Claude provider (Anthropic SDK) with prompt caching and a tool-use agent loop."""
from __future__ import annotations

import os
from typing import Any

from ..util import ReviewLoopError
from .base import LLM, LLMResult, Tool, tool_result_text


class AnthropicLLM(LLM):
    name = "anthropic"
    supports_tools = True
    default_model = "claude-sonnet-5-5"
    default_fast_model = "claude-haiku-5-5"

    def __init__(self, ws, db):
        super().__init__(ws, db)
        try:
            import anthropic  # noqa: F401
        except ImportError as e:  # pragma: no cover
            raise ReviewLoopError("Paket 'anthropic' belum terpasang: pip install 'reviewloop[claude]'") from e
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise ReviewLoopError("ANTHROPIC_API_KEY belum di-set. Isi di ~/.reviewloop/.env atau export, atau pakai llm.provider: offline.")
        import anthropic

        self.client = anthropic.Anthropic()

    @staticmethod
    def _system_blocks(system: str, cache_prefix: str | None) -> list[dict[str, Any]]:
        blocks: list[dict[str, Any]] = []
        if cache_prefix:
            # Stable prefix (system map, rules, specs) is cached across calls in one scan and across scans.
            blocks.append({"type": "text", "text": cache_prefix, "cache_control": {"type": "ephemeral"}})
        blocks.append({"type": "text", "text": system})
        return blocks

    @staticmethod
    def _usage(resp) -> tuple[int, int]:
        u = resp.usage
        tin = (getattr(u, "input_tokens", 0) or 0) + (getattr(u, "cache_creation_input_tokens", 0) or 0) \
            + (getattr(u, "cache_read_input_tokens", 0) or 0)
        return tin, getattr(u, "output_tokens", 0) or 0

    @staticmethod
    def _text(resp) -> str:
        return "".join(getattr(b, "text", "") for b in resp.content if getattr(b, "type", "") == "text")

    def _complete(self, *, task, system, prompt, model, max_tokens, cache_prefix, hints) -> LLMResult:
        resp = self.client.messages.create(
            model=model, max_tokens=max_tokens,
            system=self._system_blocks(system, cache_prefix),
            messages=[{"role": "user", "content": prompt}],
        )
        tin, tout = self._usage(resp)
        return LLMResult(text=self._text(resp), input_tokens=tin, output_tokens=tout, model=model)

    def _run_agent(self, *, task, system, prompt, tools: list[Tool], model, max_tokens, max_steps,
                   cache_prefix) -> LLMResult:
        tool_map = {t.name: t for t in tools}
        tool_defs = [{"name": t.name, "description": t.description, "input_schema": t.input_schema} for t in tools]
        messages: list[dict[str, Any]] = [{"role": "user", "content": prompt}]
        total_in = total_out = 0
        resp = None
        for step in range(max_steps + 1):
            last = step == max_steps
            kwargs: dict[str, Any] = dict(model=model, max_tokens=max_tokens,
                                          system=self._system_blocks(system, cache_prefix),
                                          messages=messages, tools=tool_defs)
            if last:
                kwargs["tool_choice"] = {"type": "none"}
            resp = self.client.messages.create(**kwargs)
            tin, tout = self._usage(resp)
            total_in += tin
            total_out += tout
            if resp.stop_reason != "tool_use":
                break
            messages.append({"role": "assistant", "content": [b.model_dump() for b in resp.content]})
            results = []
            for block in resp.content:
                if getattr(block, "type", "") != "tool_use":
                    continue
                tool = tool_map.get(block.name)
                try:
                    out = tool.fn(**(block.input or {})) if tool else f"tool '{block.name}' tidak ada"
                    results.append({"type": "tool_result", "tool_use_id": block.id, "content": tool_result_text(out)})
                except Exception as e:  # tool errors go back to the model, not up the stack
                    results.append({"type": "tool_result", "tool_use_id": block.id,
                                    "content": f"error: {e}", "is_error": True})
            if step == max_steps - 1:
                results.append({"type": "text", "text": "Batas langkah eksplorasi tercapai. Berikan jawaban akhir sekarang."})
            messages.append({"role": "user", "content": results})
        return LLMResult(text=self._text(resp) if resp else "", input_tokens=total_in,
                         output_tokens=total_out, model=model)
