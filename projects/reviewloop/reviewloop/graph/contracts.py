"""Contract files that link repos: OpenAPI, protobuf/gRPC, AsyncAPI, GraphQL schema."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from .parser import normalize_http_path


@dataclass
class ContractItem:
    kind: str     # endpoint | grpc | topic_pub | topic_sub | graphql
    name: str     # "GET /api/x" | "grpc:Svc/Method" | topic name | "graphql:Query.field"
    line: int | None
    meta: dict


def is_contract(path: str) -> bool:
    p = path.lower()
    name = Path(p).name
    return (p.endswith(".proto") or p.endswith(".graphql") or p.endswith(".gql")
            or any(k in name for k in ("openapi", "swagger", "asyncapi"))
            or (p.endswith((".yaml", ".yml", ".json")) and "/api" in p))


def parse_contract(path: str, text: str) -> list[ContractItem]:
    p = path.lower()
    if p.endswith(".proto"):
        return _proto(text)
    if p.endswith((".graphql", ".gql")):
        return _graphql(text)
    if p.endswith((".yaml", ".yml", ".json")):
        try:
            data = json.loads(text) if p.endswith(".json") else yaml.safe_load(text)
        except (ValueError, yaml.YAMLError):
            return []
        if not isinstance(data, dict):
            return []
        if "openapi" in data or "swagger" in data:
            return _openapi(data, text)
        if "asyncapi" in data:
            return _asyncapi(data)
    return []


def _openapi(data: dict, text: str) -> list[ContractItem]:
    out = []
    base = ""
    servers = data.get("servers") or []
    if servers and isinstance(servers[0], dict):
        m = re.match(r"^(?:[a-z]+://[^/]+)?(/.*)?$", str(servers[0].get("url", "")))
        base = (m.group(1) or "") if m else ""
    base = data.get("basePath", base) or ""
    for raw_path, ops in (data.get("paths") or {}).items():
        if not isinstance(ops, dict):
            continue
        path = normalize_http_path(base.rstrip("/") + raw_path)
        if not path:
            continue
        for method, op in ops.items():
            if method.lower() not in {"get", "post", "put", "patch", "delete", "head", "options"}:
                continue
            line = None
            for i, l in enumerate(text.splitlines(), 1):
                if raw_path in l:
                    line = i
                    break
            out.append(ContractItem("endpoint", f"{method.upper()} {path}", line, {
                "operationId": (op or {}).get("operationId"), "summary": (op or {}).get("summary"), "contract": "openapi"}))
    return out


def _asyncapi(data: dict) -> list[ContractItem]:
    out = []
    for ch, spec in (data.get("channels") or {}).items():
        spec = spec or {}
        if "publish" in spec:
            out.append(ContractItem("topic_pub", ch, None, {"contract": "asyncapi"}))
        if "subscribe" in spec:
            out.append(ContractItem("topic_sub", ch, None, {"contract": "asyncapi"}))
        if "publish" not in spec and "subscribe" not in spec:
            out.append(ContractItem("topic_pub", ch, None, {"contract": "asyncapi"}))
    return out


def _proto(text: str) -> list[ContractItem]:
    out = []
    service = None
    for i, line in enumerate(text.splitlines(), 1):
        m = re.match(r"\s*service\s+(\w+)", line)
        if m:
            service = m.group(1)
        m = re.match(r"\s*rpc\s+(\w+)\s*\(", line)
        if m and service:
            out.append(ContractItem("grpc", f"grpc:{service}/{m.group(1)}", i, {"service": service, "method": m.group(1),
                                                                               "contract": "proto"}))
    return out


def _graphql(text: str) -> list[ContractItem]:
    out = []
    current = None
    for i, line in enumerate(text.splitlines(), 1):
        m = re.match(r"\s*(?:extend\s+)?type\s+(Query|Mutation|Subscription)\b", line)
        if m:
            current = m.group(1)
            continue
        if current and line.strip().startswith("}"):
            current = None
            continue
        if current:
            m = re.match(r"\s*(\w+)\s*[(:]", line)
            if m:
                out.append(ContractItem("graphql", f"graphql:{current}.{m.group(1)}", i, {"contract": "graphql"}))
    return out


def parse_codeowners(text: str) -> list[tuple[str, list[str]]]:
    rules = []
    for line in text.splitlines():
        line = line.split("#")[0].strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) >= 2:
            rules.append((parts[0], parts[1:]))
    return rules


def codeowners_match(pattern: str, path: str) -> bool:
    import fnmatch

    pat = pattern
    if pat.startswith("/"):
        pat = pat[1:]
        anchored = True
    else:
        anchored = False
    if pat.endswith("/"):
        pat = pat + "*"
    if fnmatch.fnmatch(path, pat) or fnmatch.fnmatch(path, pat + "/*"):
        return True
    if pat.endswith("/*") and path.startswith(pat[:-1]):
        return True
    if not anchored and fnmatch.fnmatch(path, "*/" + pat):
        return True
    return pattern == "*"
