from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class SourceDoc:
    kind: str            # pr | comment | review | issue | slack | doc | mcp | commit | openspec
    ref: str             # stable id
    title: str
    text: str
    url: str = ""
    author: str = ""
    created_at: str = ""
    meta: dict = field(default_factory=dict)
