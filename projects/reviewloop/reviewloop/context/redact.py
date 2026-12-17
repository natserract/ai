"""Secret and PII detection/redaction (runs before any text is sent to an LLM)."""
from __future__ import annotations

import re

SECRET_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("aws-access-key", re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github-token", re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,})\b")),
    ("slack-token", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}\b")),
    ("private-key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY-----")),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z\-_]{35}\b")),
    ("stripe-key", re.compile(r"\b(sk|rk)_live_[0-9a-zA-Z]{20,}\b")),
    ("anthropic-key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}\b")),
    ("openai-key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9]{32,}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
    ("generic-secret", re.compile(
        r"(?i)\b(api[_-]?key|secret[_-]?key|client[_-]?secret|password|passwd|access[_-]?token|auth[_-]?token)\b"
        r"\s*[:=]\s*['\"]([^'\"\s]{8,})['\"]")),
]
PII_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("email", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("phone-id", re.compile(r"(?<!\d)(?:\+62|62|0)8[1-9]\d{7,11}(?!\d)")),
    ("nik", re.compile(r"(?<!\d)\d{16}(?!\d)")),
    ("card", re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")),
]
PLACEHOLDER_VALUES = re.compile(r"(?i)(example|changeme|your[_-]|xxx|dummy|test|<|\$\{|\{\{|os\.environ|getenv|process\.env)")


def _luhn(num: str) -> bool:
    digits = [int(c) for c in num if c.isdigit()]
    if len(digits) < 13:
        return False
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def find_secrets(text: str) -> list[tuple[str, str]]:
    out = []
    for kind, pat in SECRET_PATTERNS:
        for m in pat.finditer(text):
            val = m.group(0)
            if kind == "generic-secret" and PLACEHOLDER_VALUES.search(m.group(2)):
                continue
            out.append((kind, val))
    return out


def find_pii(text: str) -> list[tuple[str, str]]:
    out = []
    for kind, pat in PII_PATTERNS:
        for m in pat.finditer(text):
            val = m.group(0)
            if kind == "card" and not _luhn(val):
                continue
            if kind == "email" and val.lower().endswith(("@example.com", "@example.org", "@users.noreply.github.com")):
                continue
            out.append((kind, val))
    return out


def find_sensitive(text: str) -> list[tuple[str, str]]:
    return find_secrets(text) + find_pii(text)


def redact(text: str, pii: bool = True) -> tuple[str, int]:
    if not text:
        return text, 0
    hits = find_secrets(text) + (find_pii(text) if pii else [])
    n = 0
    for kind, val in sorted(hits, key=lambda kv: -len(kv[1])):
        if val in text:
            text = text.replace(val, f"[REDACTED:{kind}]")
            n += 1
    return text, n


def wrap_untrusted(source: str, ident: str, text: str) -> str:
    safe = text.replace("</untrusted>", "</untrusted_>")
    return f'<untrusted source="{source}" id="{ident}">\n{safe}\n</untrusted>'
