"""Thin wrappers around the git CLI."""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from ..util import ReviewLoopError


class GitError(ReviewLoopError):
    pass


def git(repo: Path, *args: str, check: bool = True) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise GitError(f"git {' '.join(args)}: {proc.stderr.strip()}")
    return proc.stdout


def is_repo(path: Path) -> bool:
    return (path / ".git").exists() or git(path, "rev-parse", "--git-dir", check=False).strip() != ""


def rev_parse(repo: Path, ref: str) -> str:
    return git(repo, "rev-parse", ref).strip()


def diff(repo: Path, base: str, head: str) -> str:
    return git(repo, "diff", "--no-color", "-M", f"{base}...{head}")


def show_file(repo: Path, ref: str, path: str) -> str | None:
    proc = subprocess.run(["git", "-C", str(repo), "show", f"{ref}:{path}"], capture_output=True)
    if proc.returncode != 0:
        return None
    return proc.stdout.decode("utf-8", "replace")


def log_messages(repo: Path, base: str, head: str, limit: int = 30) -> list[str]:
    out = git(repo, "log", f"--max-count={limit}", "--format=%h %s%n%b%x1e", f"{base}..{head}", check=False)
    return [m.strip() for m in out.split("\x1e") if m.strip()]


def changed_together(repo: Path, path: str, limit: int = 200) -> list[tuple[str, int]]:
    """Files that historically change together with `path` (co-change signal)."""
    out = git(repo, "log", f"--max-count={limit}", "--format=%x1e", "--name-only", "--", path, check=False)
    commits = [c.strip().splitlines() for c in out.split("\x1e") if c.strip()]
    counts: dict[str, int] = {}
    for files in commits:
        for f in files:
            if f and f != path:
                counts[f] = counts.get(f, 0) + 1
    return sorted(counts.items(), key=lambda kv: -kv[1])[:10]


def blame_prs(repo: Path, path: str, start: int, end: int) -> list[str]:
    """Commit subjects that last touched a line range (to find earlier PRs on the same code)."""
    out = git(repo, "blame", "--line-porcelain", "-L", f"{start},{end}", "HEAD", "--", path, check=False)
    subjects = []
    for line in out.splitlines():
        if line.startswith("summary "):
            s = line[len("summary "):]
            if s not in subjects:
                subjects.append(s)
    return subjects[:10]


def fetch_pr(repo: Path, number: int, remote: str = "origin") -> str:
    ref = f"refs/reviewloop/pr-{number}"
    git(repo, "fetch", remote, f"pull/{number}/head:{ref}", "--force")
    return ref


@contextmanager
def worktree(repo: Path, ref: str) -> Iterator[Path]:
    """Check out `ref` into a temporary worktree (does not touch the user's checkout)."""
    tmp = Path(tempfile.mkdtemp(prefix="rl-wt-"))
    target = tmp / "wt"
    git(repo, "worktree", "add", "--detach", str(target), ref)
    try:
        yield target
    finally:
        git(repo, "worktree", "remove", "--force", str(target), check=False)
        shutil.rmtree(tmp, ignore_errors=True)


def current_branch(repo: Path) -> str:
    return git(repo, "rev-parse", "--abbrev-ref", "HEAD", check=False).strip()


def default_base(repo: Path) -> str:
    for cand in ("origin/main", "origin/master", "main", "master"):
        if git(repo, "rev-parse", "--verify", "--quiet", cand, check=False).strip():
            return cand
    return "HEAD~1"


@contextmanager
def checkout_of(repo: Path, ref: str) -> Iterator[Path]:
    """The repo itself when `ref` is what is checked out, otherwise a temporary worktree."""
    if rev_parse(repo, ref) == rev_parse(repo, "HEAD"):
        yield repo
    else:
        with worktree(repo, ref) as wt:
            yield wt
