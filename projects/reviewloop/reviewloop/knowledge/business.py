"""Business model (business.yaml) and org model (org.yaml)."""
from __future__ import annotations

from dataclasses import dataclass, field

from ..util import load_yaml, glob_match


@dataclass
class Capability:
    id: str
    name: str
    description: str = ""
    critical: bool = False
    paths: list[str] = field(default_factory=list)
    repos: list[str] = field(default_factory=list)
    endpoints: list[str] = field(default_factory=list)
    journeys: list[str] = field(default_factory=list)
    compliance: list[str] = field(default_factory=list)
    revenue: str = ""


@dataclass
class Business:
    product: str = ""
    description: str = ""
    customers: list[str] = field(default_factory=list)
    revenue_flows: list[str] = field(default_factory=list)
    capabilities: list[Capability] = field(default_factory=list)
    compliance: list[str] = field(default_factory=list)
    slas: list[str] = field(default_factory=list)

    def capability(self, cid: str) -> Capability | None:
        return next((c for c in self.capabilities if c.id == cid), None)

    def for_path(self, path: str, repo: str | None = None) -> list[Capability]:
        return [c for c in self.capabilities if glob_match(path, c.paths) and (not c.repos or not repo or repo in c.repos)]


@dataclass
class Person:
    handle: str
    name: str = ""
    role: str = ""
    team: str = ""
    github: str = ""
    slack: str = ""
    email: str = ""
    language: str = ""


@dataclass
class Org:
    people: list[Person] = field(default_factory=list)
    teams: list[dict] = field(default_factory=list)
    raci: list[dict] = field(default_factory=list)

    def person(self, key: str | None) -> Person | None:
        if not key:
            return None
        k = key.lstrip("@").lower()
        for p in self.people:
            if k in {p.handle.lower(), p.github.lower(), p.slack.lower().lstrip("@"), p.email.lower()}:
                return p
        return None

    def _raci(self, capability: str, letter: str) -> Person | None:
        for row in self.raci:
            if row.get("capability") == capability:
                who = row.get({"R": "responsible", "A": "accountable", "C": "consulted", "I": "informed"}[letter])
                if isinstance(who, list):
                    who = who[0] if who else None
                return self.person(who)
        return None

    def accountable(self, capability: str) -> Person | None:
        return self._raci(capability, "A")

    def responsible(self, capability: str) -> Person | None:
        return self._raci(capability, "R")

    def is_senior(self, person: Person | None, senior_roles: list[str]) -> bool:
        if not person or not person.role:
            return False
        role = person.role.lower()
        return any(s in role.split() or role.startswith(s) or f" {s}" in role for s in senior_roles)


def load_business(ws) -> Business:
    data = load_yaml(ws.path("business.yaml"), {}) or {}
    caps = []
    for c in data.get("capabilities") or []:
        caps.append(Capability(
            id=str(c.get("id")), name=c.get("name") or str(c.get("id")), description=c.get("description", ""),
            critical=bool(c.get("critical")), paths=list(c.get("paths") or []), repos=list(c.get("repos") or []),
            endpoints=list(c.get("endpoints") or []), journeys=list(c.get("journeys") or []),
            compliance=list(c.get("compliance") or []), revenue=c.get("revenue", "")))
    return Business(product=data.get("product", ""), description=data.get("description", ""),
                    customers=list(data.get("customers") or []), revenue_flows=list(data.get("revenue_flows") or []),
                    capabilities=caps, compliance=list(data.get("compliance") or []), slas=list(data.get("slas") or []))


def load_org(ws) -> Org:
    data = load_yaml(ws.path("org.yaml"), {}) or {}
    people = [Person(handle=str(p.get("handle") or p.get("github") or p.get("name")), name=p.get("name", ""),
                     role=p.get("role", ""), team=p.get("team", ""), github=p.get("github", ""), slack=p.get("slack", ""),
                     email=p.get("email", ""), language=p.get("language", "")) for p in data.get("people") or []]
    return Org(people=people, teams=list(data.get("teams") or []), raci=list(data.get("raci") or []))


def business_context_text(biz: Business, cap_ids: list[str], lang: str = "id") -> str:
    lines = []
    if biz.product:
        lines.append(f"Produk: {biz.product}. {biz.description}".strip())
    if biz.revenue_flows:
        lines.append("Alur pendapatan: " + "; ".join(biz.revenue_flows))
    if biz.compliance:
        lines.append("Kepatuhan: " + ", ".join(biz.compliance))
    for cid in cap_ids:
        c = biz.capability(cid)
        if not c:
            continue
        flag = " [KRITIS]" if c.critical else ""
        lines.append(f"- Capability {c.name}{flag}: {c.description}")
        if c.journeys:
            lines.append(f"  journeys: {', '.join(c.journeys)}")
        if c.revenue:
            lines.append(f"  revenue: {c.revenue}")
        if c.compliance:
            lines.append(f"  compliance: {', '.join(c.compliance)}")
    return "\n".join(lines)


def assumption_confidence(*, has_verified_spec: bool, has_business_entry: bool, has_docs: bool,
                          name_only: bool = False) -> float:
    """Evidence-strength score for a business assumption (0..1)."""
    score = 0.3
    if has_business_entry:
        score += 0.25
    if has_docs:
        score += 0.15
    if has_verified_spec:
        score += 0.3
    if name_only:
        score = min(score, 0.4)
    return round(min(score, 1.0), 2)
