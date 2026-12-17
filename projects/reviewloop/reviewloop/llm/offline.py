"""Offline heuristic provider.

Produces deterministic, conservative output for every task so the full pipeline
(graph → context → skills → critic → report → approval) runs without an API key.
Deterministic checks (security patterns, migrations, contracts, tests) live in the
skills' heuristics and still produce real findings in this mode.
"""
from __future__ import annotations

import json
import re

from .base import LLM, LLMResult

_KEY_SENT = re.compile(
    r"(decid|agreed|sepakat|putus|must|harus|wajib|tidak boleh|jangan|should|deadline|block|risk|risiko|\?)",
    re.I,
)

_T = {
    "id": {
        "risk": {"high": "tinggi", "medium": "sedang", "low": "rendah"},
        "tldr": "PR **{title}** mengubah {n_changed} simbol di {n_files} file. "
                "Perubahan ini menjangkau {n_affected} titik lain{repos}{caps}. "
                "Risiko keseluruhan: **{risk}**{findings}.",
        "findings": " — {parts}",
        "repos": " di {n} repo",
        "caps": ", termasuk capability {caps}",
        "summary": "{kind} `{name}` di `{path}`",
        "placeholder_def": "(draft) Definisi belum ditulis — mohon dilengkapi oleh pemilik domain.",
    },
    "en": {
        "risk": {"high": "high", "medium": "medium", "low": "low"},
        "tldr": "PR **{title}** changes {n_changed} symbols across {n_files} files. "
                "It reaches {n_affected} other places{repos}{caps}. Overall risk: **{risk}**{findings}.",
        "findings": " — {parts}",
        "repos": " in {n} repos",
        "caps": ", including capability {caps}",
        "summary": "{kind} `{name}` in `{path}`",
        "placeholder_def": "(draft) Definition not written yet — please complete.",
    },
}


def _t(lang: str) -> dict:
    return _T.get(lang, _T["en"])


class OfflineLLM(LLM):
    name = "offline"

    def _complete(self, *, task, system, prompt, model, max_tokens, cache_prefix, hints) -> LLMResult:
        hints = hints or {}
        base = task.split(":")[0]
        handler = getattr(self, f"_task_{base}", None)
        text = handler(hints, prompt) if handler else ""
        return LLMResult(text=text, model="offline")

    # ---- task handlers -----------------------------------------------
    def _task_summary(self, h, prompt):
        doc = (h.get("docstring") or "").strip().splitlines()
        if doc and doc[0].strip():
            return doc[0].strip()[:200]
        return _t(h.get("lang", "id"))["summary"].format(kind=h.get("kind", "symbol"), name=h.get("name", "?"),
                                                         path=h.get("path", "?"))

    def _task_tldr(self, h, prompt):
        t = _t(h.get("lang", "id"))
        fs = h.get("findings") or {}
        parts = ", ".join(f"{v} {k}" for k, v in fs.items() if v)
        repos = h.get("repos") or []
        caps = h.get("capabilities") or []
        return t["tldr"].format(
            title=h.get("title", "PR"), n_changed=len(h.get("changed") or []), n_files=h.get("n_files", 0),
            n_affected=h.get("affected_count", 0),
            repos=t["repos"].format(n=len(repos)) if len(repos) > 1 else "",
            caps=t["caps"].format(caps=", ".join(caps)) if caps else "",
            risk=t["risk"].get(h.get("risk", "low"), h.get("risk", "low")),
            findings=t["findings"].format(parts=parts) if parts else "",
        )

    def _task_distill(self, h, prompt):
        text = h.get("text") or prompt
        sents = re.split(r"(?<=[.!?\n])\s+", text)
        keep = [s.strip() for s in sents if _KEY_SENT.search(s)][:8]
        return "\n".join(f"- {s[:240]}" for s in keep) or "- (tidak ada keputusan/constraint yang terdeteksi)"

    def _task_skill(self, h, prompt):
        return json.dumps({"findings": []})

    def _task_critic(self, h, prompt):
        verdicts = [{"idx": f["idx"], "keep": bool(f.get("evidence")), "reason": "offline: bukti ada" if f.get("evidence")
                     else "offline: tanpa bukti"} for f in h.get("findings", [])]
        return json.dumps({"verdicts": verdicts})

    def _task_questions(self, h, prompt):
        return json.dumps({"questions": []})

    def _task_spec_change(self, h, prompt):
        title = h.get("title", "Perubahan")
        changed = h.get("changed_symbols") or []
        cap = h.get("capability") or "general"
        lang = h.get("lang", "id")
        why = "Mengapa" if lang == "id" else "Why"
        what = "Apa yang berubah" if lang == "id" else "What changes"
        proposal = f"## {why}\n\n{title}\n\n## {what}\n\n" + "\n".join(f"- `{s}`" for s in changed[:20])
        design = ("## Dampak\n\n" if lang == "id" else "## Impact\n\n") + "\n".join(
            f"- {a}" for a in (h.get("affected") or [])[:20])
        return json.dumps({
            "proposal": proposal, "design": design,
            "tasks": "- [ ] Verifikasi requirement oleh pemilik capability\n- [ ] Lengkapi scenario",
            "deltas": [{"capability": cap, "added": [], "modified": [], "removed": []}],
        }, ensure_ascii=False)

    def _task_glossary_define(self, h, prompt):
        t = _t(h.get("lang", "id"))
        return json.dumps({"terms": [
            {"term": term, "definition": t["placeholder_def"], "explanation": "", "category": "teknis", "level": "menengah"}
            for term in h.get("terms", [])
        ]}, ensure_ascii=False)

    def _task_harness_propose(self, h, prompt):
        return json.dumps({"edits": []})
