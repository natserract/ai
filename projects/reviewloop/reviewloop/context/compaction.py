"""Context compaction: token budgets per slot, thread distillation, citation-preserving packing."""
from __future__ import annotations

from dataclasses import dataclass, field

from ..util import estimate_tokens, truncate_tokens

SLOTS = ("diff", "graph", "spec", "discussion", "business")


@dataclass
class Item:
    id: str              # citation id, e.g. "S3"
    slot: str
    layer: str           # L1..L4
    title: str
    text: str
    priority: float = 1.0
    ref: str = ""        # url / path / node id (for provenance)
    kind: str = ""

    @property
    def tokens(self) -> int:
        return estimate_tokens(self.text) + 12


def allocate(total: int, ratios: dict[str, float], demand: dict[str, int]) -> dict[str, int]:
    """Give each slot min(demand, share); redistribute what is left to slots that still need more."""
    alloc = {s: min(demand.get(s, 0), int(total * ratios.get(s, 0))) for s in SLOTS}
    left = total - sum(alloc.values())
    for _ in range(3):
        unmet = {s: demand.get(s, 0) - alloc[s] for s in SLOTS if demand.get(s, 0) > alloc[s]}
        if left <= 0 or not unmet:
            break
        total_unmet = sum(unmet.values())
        for s, need in unmet.items():
            extra = min(need, int(left * need / total_unmet))
            alloc[s] += extra
        left = total - sum(alloc.values())
    return alloc


def pack(items: list[Item], budget: int) -> tuple[list[Item], list[Item]]:
    """Highest-priority items first; the last one that does not fit is truncated, the rest dropped."""
    chosen, dropped = [], []
    used = 0
    for it in sorted(items, key=lambda i: -i.priority):
        if used + it.tokens <= budget:
            chosen.append(it)
            used += it.tokens
        elif budget - used > 120:
            it = Item(**{**it.__dict__, "text": truncate_tokens(it.text, budget - used - 20)})
            chosen.append(it)
            used = budget
        else:
            dropped.append(it)
    return chosen, dropped


def distill(llm, text: str, *, lang: str = "id", title: str = "") -> str:
    """Thread → decisions, constraints and open questions (keeps the source short and citable)."""
    if estimate_tokens(text) < 250:
        return text
    system = ("Ringkas diskusi berikut menjadi poin: KEPUTUSAN, CONSTRAINT, dan PERTANYAAN TERBUKA. "
              "Buang basa-basi. Maks 8 bullet. Tulis dalam bahasa: " + lang)
    res = llm.complete("distill", system, text[:24000], fast=True, use_cache=True, max_tokens=500,
                       hints={"text": text, "lang": lang})
    return res.text.strip() or truncate_tokens(text, 300)


def render_slot(items: list[Item]) -> str:
    from .redact import wrap_untrusted

    parts = []
    for it in items:
        header = f"[{it.id}] {it.title}" + (f" ({it.ref})" if it.ref else "")
        body = it.text
        if it.kind in ("github", "slack", "doc", "mcp", "issue", "comment", "pr"):
            body = wrap_untrusted(it.kind, it.id, body)
        parts.append(f"{header}\n{body}")
    return "\n\n".join(parts)


@dataclass
class Bundle:
    cache_prefix: str
    slots: dict[str, str]
    citations: dict[str, str]
    items: list[Item] = field(default_factory=list)
    dropped: list[Item] = field(default_factory=list)
    budget: dict[str, int] = field(default_factory=dict)

    def text(self, slots: tuple[str, ...] = SLOTS) -> str:
        names = {"diff": "PERUBAHAN (L3)", "graph": "DAMPAK & GRAPH (L2)", "spec": "SPEC & DOSSIER (L1)",
                 "discussion": "DISKUSI & SUMBER", "business": "BISNIS, ORG & GLOSSARY (L1)"}
        return "\n\n".join(f"## {names[s]}\n{self.slots[s]}" for s in slots if self.slots.get(s))

    @property
    def included_refs(self) -> list[str]:
        return [it.ref for it in self.items if it.ref]
