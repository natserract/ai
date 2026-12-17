"""Dependency manifests (shared by the graph and the security skill)."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

try:
    import tomllib
except ImportError:  # pragma: no cover
    tomllib = None

MANIFEST_NAMES = {"package.json", "requirements.txt", "pyproject.toml", "go.mod", "pom.xml", "Pipfile",
                  "requirements-dev.txt"}


@dataclass
class Dependency:
    ecosystem: str   # npm | PyPI | Go | Maven
    name: str
    version: str | None
    manifest: str
    line: int | None = None


@dataclass
class Manifest:
    path: str
    ecosystem: str
    package_name: str | None
    deps: list[Dependency]


def is_manifest(path: str) -> bool:
    name = Path(path).name
    return name in MANIFEST_NAMES or (name.startswith("requirements") and name.endswith(".txt"))


def _line_of(text: str, needle: str) -> int | None:
    for i, line in enumerate(text.splitlines(), 1):
        if needle in line:
            return i
    return None


def parse_manifest(path: str, text: str) -> Manifest | None:
    name = Path(path).name
    try:
        if name == "package.json":
            data = json.loads(text)
            deps = []
            for section in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
                for dep, ver in (data.get(section) or {}).items():
                    v = re.sub(r"^[\^~>=<\s]+", "", str(ver)) or None
                    deps.append(Dependency("npm", dep, v, path, _line_of(text, f'"{dep}"')))
            return Manifest(path, "npm", data.get("name"), deps)
        if name.startswith("requirements") and name.endswith(".txt"):
            deps = []
            for i, line in enumerate(text.splitlines(), 1):
                line = line.split("#")[0].strip()
                if not line or line.startswith(("-", "git+", "http")):
                    continue
                m = re.match(r"^([A-Za-z0-9_.\-\[\]]+)\s*(==|>=|~=|<=|>|<)?\s*([\w.\-*]+)?", line)
                if m:
                    pkg = re.sub(r"\[.*\]", "", m.group(1))
                    ver = m.group(3) if m.group(2) == "==" else None
                    deps.append(Dependency("PyPI", pkg, ver, path, i))
            return Manifest(path, "PyPI", None, deps)
        if name == "pyproject.toml" and tomllib:
            data = tomllib.loads(text)
            proj = data.get("project") or {}
            deps = []
            for spec in proj.get("dependencies") or []:
                m = re.match(r"^([A-Za-z0-9_.\-]+)(?:\[.*\])?\s*(==\s*([\w.]+))?", spec)
                if m:
                    deps.append(Dependency("PyPI", m.group(1), m.group(3), path, _line_of(text, m.group(1))))
            return Manifest(path, "PyPI", proj.get("name"), deps)
        if name == "go.mod":
            mod = re.search(r"^module\s+(\S+)", text, re.M)
            deps = []
            for i, line in enumerate(text.splitlines(), 1):
                m = re.match(r"^\s*(?:require\s+)?([\w.\-/]+\.[\w.\-/]+)\s+(v[\w.\-+]+)", line)
                if m and not line.strip().startswith("module"):
                    deps.append(Dependency("Go", m.group(1), m.group(2), path, i))
            return Manifest(path, "Go", mod.group(1) if mod else None, deps)
        if name == "pom.xml":
            deps = []
            for m in re.finditer(r"<dependency>\s*<groupId>([^<]+)</groupId>\s*<artifactId>([^<]+)</artifactId>"
                                 r"(?:\s*<version>([^<]+)</version>)?", text):
                deps.append(Dependency("Maven", f"{m.group(1)}:{m.group(2)}", m.group(3), path,
                                       _line_of(text, m.group(2))))
            gid = re.search(r"<groupId>([^<]+)</groupId>\s*<artifactId>([^<]+)</artifactId>", text)
            return Manifest(path, "Maven", f"{gid.group(1)}:{gid.group(2)}" if gid else None, deps)
    except (ValueError, KeyError, TypeError):
        return None
    return None


def import_name_candidates(dep: Dependency) -> set[str]:
    """Module names a dependency is typically imported as (for reachability)."""
    n = dep.name
    out = {n, n.lower(), n.replace("-", "_").lower()}
    if dep.ecosystem == "PyPI":
        alias = {"pyyaml": "yaml", "beautifulsoup4": "bs4", "pillow": "PIL", "scikit-learn": "sklearn",
                 "python-dateutil": "dateutil", "pyjwt": "jwt", "opencv-python": "cv2", "protobuf": "google.protobuf"}
        if n.lower() in alias:
            out.add(alias[n.lower()])
    if dep.ecosystem == "Maven" and ":" in n:
        out.add(n.split(":")[0])
    return out
