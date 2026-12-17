"""Pick the skills that apply to a PR from features of its diff."""
from __future__ import annotations

import re

from ..graph.manifests import is_manifest
from ..graph.parser import language_for
from ..util import glob_match
from .base import Skill


def select_skills(skills: list[Skill], ctx) -> list[tuple[Skill, str]]:
    paths = [fd.path for fd in ctx.diffs]
    langs = {language_for(p) for p in paths} - {None}
    labels = {l.lower() for l in (ctx.meta.get("labels") or [])}
    added = "\n".join(l for fd in ctx.diffs for l in fd.added.values())
    cross = bool(ctx.impact and ctx.impact.cross_repo_consumers())
    critical = bool(ctx.impact and any(c["critical"] for c in ctx.impact.capabilities))
    manifests = any(is_manifest(p) for p in paths)
    out = []
    for s in skills:
        t = s.triggers or {}
        reason = None
        if t.get("always"):
            reason = "always"
        elif t.get("paths") and any(glob_match(p, t["paths"]) for p in paths):
            reason = "paths"
        elif t.get("languages") and langs & {l.lower() for l in t["languages"]}:
            reason = "languages"
        elif t.get("labels") and labels & {l.lower() for l in t["labels"]}:
            reason = "labels"
        elif t.get("content") and any(re.search(rx, added, re.I | re.M) for rx in t["content"]):
            reason = "content"
        elif t.get("cross_repo") and cross:
            reason = "cross_repo"
        elif t.get("critical_capability") and critical:
            reason = "critical_capability"
        elif t.get("manifests") and manifests:
            reason = "manifests"
        if reason:
            out.append((s, reason))
    return out
