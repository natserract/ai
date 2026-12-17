"""Unified diff parsing."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$")


@dataclass
class Hunk:
    old_start: int
    old_len: int
    new_start: int
    new_len: int
    header: str
    lines: list[str] = field(default_factory=list)


@dataclass
class FileDiff:
    path: str
    old_path: str | None
    status: str  # added | modified | deleted | renamed
    hunks: list[Hunk] = field(default_factory=list)
    added: dict[int, str] = field(default_factory=dict)     # new line no -> text
    removed: dict[int, str] = field(default_factory=dict)   # old line no -> text
    binary: bool = False

    @property
    def touched_new_lines(self) -> set[int]:
        """Lines in the new file that were added, plus the anchor line of pure deletions."""
        lines = set(self.added)
        for h in self.hunks:
            if not any(l.startswith("+") for l in h.lines) and any(l.startswith("-") for l in h.lines):
                lines.add(max(1, h.new_start))
        return lines

    def patch_text(self, max_lines: int = 400) -> str:
        out: list[str] = []
        for h in self.hunks:
            out.append(h.header)
            out.extend(h.lines)
        if len(out) > max_lines:
            out = out[:max_lines] + [f"… ({len(out) - max_lines} baris lagi)"]
        return "\n".join(out)


def parse_diff(text: str) -> list[FileDiff]:
    files: list[FileDiff] = []
    cur: FileDiff | None = None
    hunk: Hunk | None = None
    old_no = new_no = 0
    old_path = new_path = None
    for raw in text.splitlines():
        if raw.startswith("diff --git "):
            m = re.match(r"diff --git a/(.*?) b/(.*)$", raw)
            old_path, new_path = (m.group(1), m.group(2)) if m else (None, None)
            cur = FileDiff(path=new_path or "", old_path=old_path, status="modified")
            files.append(cur)
            hunk = None
            continue
        if cur is None:
            # tolerate diffs without "diff --git" header
            if raw.startswith("--- "):
                cur = FileDiff(path="", old_path=None, status="modified")
                files.append(cur)
            else:
                continue
        if raw.startswith("new file mode"):
            cur.status = "added"
        elif raw.startswith("deleted file mode"):
            cur.status = "deleted"
        elif raw.startswith("rename from "):
            cur.status = "renamed"
            cur.old_path = raw[len("rename from "):]
        elif raw.startswith("rename to "):
            cur.path = raw[len("rename to "):]
        elif raw.startswith("Binary files"):
            cur.binary = True
        elif raw.startswith("--- ") and hunk is None:
            p = raw[4:].strip()
            if p != "/dev/null":
                cur.old_path = p[2:] if p.startswith("a/") else p
            else:
                cur.status = "added"
        elif raw.startswith("+++ ") and hunk is None:
            p = raw[4:].strip()
            if p != "/dev/null":
                cur.path = p[2:] if p.startswith("b/") else p
            else:
                cur.status = "deleted"
                cur.path = cur.old_path or cur.path
        elif raw.startswith("@@"):
            m = HUNK_RE.match(raw)
            if not m:
                continue
            hunk = Hunk(int(m.group(1)), int(m.group(2) or 1), int(m.group(3)), int(m.group(4) or 1), raw)
            cur.hunks.append(hunk)
            old_no, new_no = hunk.old_start, hunk.new_start
        elif hunk is not None:
            if raw.startswith("+"):
                cur.added[new_no] = raw[1:]
                new_no += 1
            elif raw.startswith("-"):
                cur.removed[old_no] = raw[1:]
                old_no += 1
            elif raw.startswith("\\"):
                pass
            else:
                old_no += 1
                new_no += 1
            hunk.lines.append(raw)
    return [f for f in files if f.path]


def added_text(files: list[FileDiff]) -> str:
    return "\n".join(line for f in files for line in f.added.values())
