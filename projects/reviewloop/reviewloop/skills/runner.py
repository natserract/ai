"""Run a skill as an isolated sub-agent: heuristics + LLM (optionally agentic with graph tools)."""
from __future__ import annotations

import json

from ..graph import query as gq
from ..knowledge import openspec
from ..llm.base import Tool
from ..review.models import Finding, SEV_RANK
from ..util import parse_json_loose
from .base import Skill
from .heuristics import HEURISTICS

OUTPUT_SPEC = """Format output (JSON):
{"findings": [{
  "severity": "blocker|major|minor|nit|info",
  "category": "<area>/<jenis>, mis. security/sql-injection",
  "title": "judul singkat",
  "body": "penjelasan untuk reviewer",
  "path": "path file", "line": <nomor baris di file versi baru atau null>,
  "evidence": "kutipan baris kode atau rujukan [S#] — WAJIB",
  "why": "kenapa ini penting (kaitkan ke spec/bisnis bila ada)",
  "suggestion": "saran perbaikan konkret",
  "confidence": 0.0-1.0,
  "cwe": "CWE-xxx atau null"
}]}
Aturan: hanya laporkan yang didukung bukti di konteks. Jika tidak ada temuan, kembalikan {"findings": []}.
Jangan ulangi temuan heuristik yang sudah tercantum."""


def agent_tools(ctx) -> list[Tool]:
    ws, db = ctx.ws, ctx.db
    return [
        Tool("who_calls", "Siapa yang memanggil/memakai simbol, endpoint, topic, atau tabel ini (lintas repo).",
             {"type": "object", "properties": {"ref": {"type": "string", "description": "nama simbol atau node id"}},
              "required": ["ref"]}, lambda ref: gq.who_calls(db, ref)),
        Tool("callees", "Apa saja yang dipanggil/dipakai oleh simbol ini.",
             {"type": "object", "properties": {"ref": {"type": "string"}}, "required": ["ref"]},
             lambda ref: gq.callees(db, ref)),
        Tool("find_contract", "Cari endpoint/topic/tabel dan siapa producer serta consumer-nya.",
             {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
             lambda query: gq.find_contract(db, query)),
        Tool("read_symbol", "Baca kode sebuah simbol (L4 mentah) beserta ringkasannya.",
             {"type": "object", "properties": {"ref": {"type": "string"}}, "required": ["ref"]},
             lambda ref: gq.read_symbol(ws, db, ref)),
        Tool("get_spec", "Ambil spec OpenSpec sebuah capability (requirement + scenario).",
             {"type": "object", "properties": {"capability": {"type": "string"}}, "required": ["capability"]},
             lambda capability: (openspec.read_spec(ws, capability).render() if openspec.read_spec(ws, capability)
                                 else f"spec '{capability}' belum ada")),
        Tool("search", "Cari simbol berdasarkan nama.",
             {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
             lambda query: gq.find_nodes(db, query)),
    ]


def _system(skill: Skill, ctx) -> str:
    rules = ((ctx.harness.get("skills") or {}).get(skill.name) or {}).get("rules") or []
    rules_txt = "\n".join(f"- {r}" for r in rules)
    return (f"Kamu adalah sub-agent review '{skill.name}'. {skill.description}\n\n{skill.instructions}\n\n"
            + (f"Aturan tim yang sudah diadopsi:\n{rules_txt}\n\n" if rules_txt else "")
            + f"Tulis semua teks untuk manusia dalam bahasa '{ctx.lang}'. Nama simbol, path, ID CVE dan kode tidak diterjemahkan.")


def run_skill(skill: Skill, ctx) -> list[Finding]:
    findings: list[Finding] = []
    heur = HEURISTICS.get(skill.name)
    if heur:
        try:
            findings += heur(ctx, skill.name)
        except Exception as e:
            ctx.warnings.append(f"heuristik {skill.name} gagal: {e}")
    if skill.kind != "findings":
        return findings
    known = "\n".join(f"- [{f.severity}] {f.title} ({f.path}:{f.line})" for f in findings) or "- (tidak ada)"
    prompt = (f"{ctx.bundle.text()}\n\n## TEMUAN HEURISTIK (sudah dicatat)\n{known}\n\n{OUTPUT_SPEC}")
    try:
        if skill.agentic:
            res = ctx.llm.run_agent(f"skill:{skill.name}", _system(skill, ctx), prompt, agent_tools(ctx),
                                    cache_prefix=ctx.bundle.cache_prefix, hints={"skill": skill.name})
        else:
            res = ctx.llm.complete(f"skill:{skill.name}", _system(skill, ctx), prompt,
                                   cache_prefix=ctx.bundle.cache_prefix, hints={"skill": skill.name})
        data = parse_json_loose(res.text) if res.text.strip() else {"findings": []}
    except ValueError:
        ctx.warnings.append(f"skill {skill.name}: output model bukan JSON valid")
        data = {"findings": []}
    except Exception as e:
        ctx.warnings.append(f"skill {skill.name} gagal: {e}")
        data = {"findings": []}
    for raw in (data or {}).get("findings", []) if isinstance(data, dict) else []:
        if not isinstance(raw, dict) or not raw.get("title"):
            continue
        f = Finding(skill=skill.name, severity=str(raw.get("severity", "minor")), category=str(raw.get("category", skill.name)),
                    title=str(raw["title"])[:200], body=str(raw.get("body", "")), path=raw.get("path"), line=raw.get("line"),
                    evidence=str(raw.get("evidence", "")), why=str(raw.get("why", "")), suggestion=str(raw.get("suggestion", "")),
                    confidence=raw.get("confidence", 0.6), cwe=raw.get("cwe"), meta={"llm": True}).normalize()
        findings.append(f)
    if skill.severity_floor:
        floor = SEV_RANK.get(skill.severity_floor, 99)
        findings = [f for f in findings if SEV_RANK.get(f.severity, 9) <= floor]
    return findings


def dedupe(findings: list[Finding]) -> list[Finding]:
    out: dict[tuple, Finding] = {}
    for f in findings:
        key = (f.path, f.line, f.category.split("/")[-1]) if f.line else (f.fingerprint,)
        if key not in out or f.confidence > out[key].confidence:
            out[key] = f
    return list(out.values())


def findings_json(findings: list[Finding]) -> str:
    return json.dumps([f.__dict__ for f in findings], ensure_ascii=False, default=str)
