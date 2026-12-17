"""GitHub REST client: PR metadata, diff, comments, linked issues; sticky comment + inline review."""
from __future__ import annotations

import os
import re

import httpx

from ..util import ReviewLoopError
from .base import SourceDoc

STICKY_MARKER = "<!-- reviewloop:summary -->"
FINDING_MARKER = "<!-- reviewloop:finding:{id} -->"


class GitHubError(ReviewLoopError):
    pass


class GitHubClient:
    def __init__(self, repo: str, token: str | None = None, api: str | None = None):
        self.repo = repo
        self.token = token or os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
        self.api = (api or os.environ.get("GITHUB_API_URL") or "https://api.github.com").rstrip("/")
        self.client = httpx.Client(timeout=60, headers=self._headers())

    def _headers(self, accept: str = "application/vnd.github+json") -> dict:
        h = {"Accept": accept, "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "reviewloop"}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        return h

    @property
    def can_write(self) -> bool:
        return bool(self.token)

    def _req(self, method: str, path: str, **kw):
        url = path if path.startswith("http") else f"{self.api}{path}"
        r = self.client.request(method, url, **kw)
        if r.status_code >= 400:
            raise GitHubError(f"GitHub {method} {path}: {r.status_code} {r.text[:300]}")
        return r

    def _paged(self, path: str, limit: int = 300) -> list[dict]:
        out, url = [], f"{self.api}{path}"
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}per_page=100"
        while url and len(out) < limit:
            r = self._req("GET", url)
            out += r.json()
            m = re.search(r'<([^>]+)>;\s*rel="next"', r.headers.get("link", ""))
            url = m.group(1) if m else None
        return out[:limit]

    # ---- reads --------------------------------------------------------
    def pr(self, n: int) -> dict:
        return self._req("GET", f"/repos/{self.repo}/pulls/{n}").json()

    def pr_diff(self, n: int) -> str:
        r = self._req("GET", f"/repos/{self.repo}/pulls/{n}", headers=self._headers("application/vnd.github.v3.diff"))
        return r.text

    def pr_files(self, n: int) -> list[dict]:
        return self._paged(f"/repos/{self.repo}/pulls/{n}/files")

    def issue_comments(self, n: int) -> list[dict]:
        return self._paged(f"/repos/{self.repo}/issues/{n}/comments")

    def review_comments(self, n: int) -> list[dict]:
        return self._paged(f"/repos/{self.repo}/pulls/{n}/comments")

    def reviews(self, n: int) -> list[dict]:
        return self._paged(f"/repos/{self.repo}/pulls/{n}/reviews")

    def issue(self, n: int, repo: str | None = None) -> dict:
        return self._req("GET", f"/repos/{repo or self.repo}/issues/{n}").json()

    def commits(self, n: int) -> list[dict]:
        return self._paged(f"/repos/{self.repo}/pulls/{n}/commits")

    def comment_reactions(self, comment_id: int) -> list[dict]:
        return self._paged(f"/repos/{self.repo}/pulls/comments/{comment_id}/reactions")

    # ---- writes -------------------------------------------------------
    def upsert_sticky(self, n: int, body: str) -> dict:
        body = f"{STICKY_MARKER}\n{body}"
        for c in self.issue_comments(n):
            if STICKY_MARKER in (c.get("body") or ""):
                return self._req("PATCH", f"/repos/{self.repo}/issues/comments/{c['id']}", json={"body": body}).json()
        return self._req("POST", f"/repos/{self.repo}/issues/{n}/comments", json={"body": body}).json()

    def post_comment(self, n: int, body: str) -> dict:
        return self._req("POST", f"/repos/{self.repo}/issues/{n}/comments", json={"body": body}).json()

    def create_review(self, n: int, commit_id: str, comments: list[dict], body: str = "") -> dict:
        payload = {"commit_id": commit_id, "event": "COMMENT", "body": body,
                   "comments": [{"path": c["path"], "line": c["line"], "side": "RIGHT", "body": c["body"]} for c in comments]}
        return self._req("POST", f"/repos/{self.repo}/pulls/{n}/reviews", json=payload).json()


LINK_RE = re.compile(r"(?:(?P<repo>[\w.-]+/[\w.-]+))?#(?P<num>\d+)")


def linked_issue_refs(text: str, default_repo: str) -> list[tuple[str, int]]:
    out = []
    for m in LINK_RE.finditer(text or ""):
        ref = (m.group("repo") or default_repo, int(m.group("num")))
        if ref not in out:
            out.append(ref)
    return out[:5]


def gather_pr(gh: GitHubClient, n: int) -> tuple[dict, str, list[SourceDoc]]:
    pr = gh.pr(n)
    diff = gh.pr_diff(n)
    docs = [SourceDoc("pr", f"pr#{n}", f"PR #{n}: {pr.get('title')}", pr.get("body") or "", pr.get("html_url", ""),
                      (pr.get("user") or {}).get("login", ""), pr.get("created_at", ""))]
    for c in gh.issue_comments(n):
        if STICKY_MARKER in (c.get("body") or ""):
            continue
        docs.append(SourceDoc("comment", f"comment:{c['id']}", f"Komentar {c['user']['login']}", c.get("body") or "",
                              c.get("html_url", ""), c["user"]["login"], c.get("created_at", "")))
    for c in gh.review_comments(n):
        if "reviewloop:finding" in (c.get("body") or ""):
            continue
        docs.append(SourceDoc("review", f"review:{c['id']}", f"Review {c['user']['login']} di {c.get('path')}",
                              c.get("body") or "", c.get("html_url", ""), c["user"]["login"], c.get("created_at", ""),
                              {"path": c.get("path"), "line": c.get("line")}))
    for repo, num in linked_issue_refs(pr.get("body") or "", gh.repo):
        if num == n and repo == gh.repo:
            continue
        try:
            iss = gh.issue(num, repo)
            docs.append(SourceDoc("issue", f"issue:{repo}#{num}", f"Issue {repo}#{num}: {iss.get('title')}",
                                  iss.get("body") or "", iss.get("html_url", ""), (iss.get("user") or {}).get("login", "")))
        except GitHubError:
            continue
    try:
        for c in gh.commits(n)[:30]:
            msg = (c.get("commit") or {}).get("message", "")
            if msg:
                docs.append(SourceDoc("commit", f"commit:{c['sha'][:10]}", f"Commit {c['sha'][:7]}", msg, c.get("html_url", "")))
    except GitHubError:
        pass
    meta = {"title": pr.get("title"), "body": pr.get("body") or "", "author": (pr.get("user") or {}).get("login"),
            "labels": [l["name"] for l in pr.get("labels") or []], "base": (pr.get("base") or {}).get("sha"),
            "head": (pr.get("head") or {}).get("sha"), "base_ref": (pr.get("base") or {}).get("ref"),
            "url": pr.get("html_url"), "number": n, "merged": pr.get("merged")}
    return meta, diff, docs
