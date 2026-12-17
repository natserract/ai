"""Structural parsing with tree-sitter.

Extracts, per file:
  * symbols: functions, classes, methods (with line ranges, docstring, content hash)
  * refs: calls, imports, HTTP routes exposed, HTTP client calls, event publish/subscribe,
    SQL table reads/writes, feature-flag checks, gRPC client calls

The output is language-neutral so the indexer can build one graph across repos.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from ..util import sha

EXT_LANG = {
    ".py": "python", ".js": "javascript", ".jsx": "javascript", ".mjs": "javascript", ".cjs": "javascript",
    ".ts": "typescript", ".tsx": "tsx", ".go": "go", ".java": "java",
}

HTTP_VERBS = {"get", "post", "put", "patch", "delete", "head", "options"}
ROUTER_RECEIVERS = re.compile(r"(^|\.)(app|router|api|server|r|route|routes|blueprint|bp|e|g|v1|v2|engine|mux)$", re.I)
CLIENT_RECEIVERS = re.compile(r"(requests|httpx|axios|client|http|session|fetch|api|apiclient|httpclient|resttemplate|webclient|got|superagent|ky)$", re.I)
BROKER_WORDS = re.compile(r"(producer|publisher|kafka|bus|broker|queue|pubsub|events?|sns|sqs|nats|rabbit|channel|topic|emitter)", re.I)
PUBLISH_CALLS = {"publish", "produce", "publish_event", "publishevent", "send_event", "sendevent"}
SUBSCRIBE_CALLS = {"subscribe", "consume", "subscribe_to", "add_listener", "addlistener"}
FLAG_CALLS = {"is_enabled", "isenabled", "is_feature_enabled", "feature_enabled", "isfeatureenabled",
              "variation", "boolvariation", "get_flag", "getflag", "flag_enabled", "flagenabled"}
NOISE_CALLS = {
    "print", "len", "str", "int", "float", "bool", "list", "dict", "set", "tuple", "range", "isinstance",
    "getattr", "setattr", "hasattr", "super", "map", "filter", "zip", "enumerate", "sorted", "min", "max", "sum",
    "open", "format", "append", "extend", "join", "split", "strip", "replace", "get", "items", "keys", "values",
    "push", "pop", "log", "error", "warn", "info", "debug", "then", "catch", "toString", "json", "parse",
    "stringify", "require", "Error", "Promise", "resolve", "reject", "forEach", "includes", "indexOf", "slice",
    "Println", "Printf", "Sprintf", "Errorf", "make", "new", "panic", "equals", "add", "put", "size", "length",
    "update", "copy", "lower", "upper", "encode", "decode", "now", "sleep", "assert", "assertEqual", "expect",
}
SQL_READ = re.compile(r"\b(?:FROM|JOIN)\s+[`\"\[]?([a-zA-Z_][\w.]*)", re.I)
SQL_WRITE = re.compile(r"\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM|MERGE\s+INTO|ALTER\s+TABLE|DROP\s+TABLE|CREATE\s+TABLE)\s+(?:IF\s+(?:NOT\s+)?EXISTS\s+)?[`\"\[]?([a-zA-Z_][\w.]*)", re.I)
SQL_HINT = re.compile(r"\b(SELECT|INSERT|UPDATE|DELETE|ALTER|CREATE|DROP)\b", re.I)
SPRING_MAPPING = {"GetMapping": "GET", "PostMapping": "POST", "PutMapping": "PUT", "PatchMapping": "PATCH",
                  "DeleteMapping": "DELETE", "RequestMapping": "ANY"}


@dataclass
class Symbol:
    name: str
    qualname: str
    kind: str          # function | method | class
    start: int         # 1-based
    end: int
    docstring: str = ""
    hash: str = ""
    signature: str = ""


@dataclass
class Ref:
    kind: str          # call | import | route | http_client | publish | subscribe | sql_read | sql_write | flag | grpc_call
    name: str
    line: int
    scope: str | None  # enclosing symbol qualname
    meta: dict = field(default_factory=dict)


@dataclass
class ParsedFile:
    path: str
    language: str
    symbols: list[Symbol] = field(default_factory=list)
    refs: list[Ref] = field(default_factory=list)
    lines: int = 0


@lru_cache(maxsize=None)
def _parser(lang: str):
    from tree_sitter import Language, Parser

    if lang == "python":
        import tree_sitter_python as m
        language = Language(m.language())
    elif lang == "javascript":
        import tree_sitter_javascript as m
        language = Language(m.language())
    elif lang == "typescript":
        import tree_sitter_typescript as m
        language = Language(m.language_typescript())
    elif lang == "tsx":
        import tree_sitter_typescript as m
        language = Language(m.language_tsx())
    elif lang == "go":
        import tree_sitter_go as m
        language = Language(m.language())
    elif lang == "java":
        import tree_sitter_java as m
        language = Language(m.language())
    else:
        raise KeyError(lang)
    return Parser(language)


def language_for(path: str) -> str | None:
    return EXT_LANG.get(Path(path).suffix.lower())


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _text(node, src: bytes) -> str:
    return src[node.start_byte:node.end_byte].decode("utf-8", "replace")


def _strip_quotes(s: str) -> str:
    s = s.strip()
    for prefix in ("f", "r", "b", "rb", "br", "fr", "rf", "u"):
        if s.lower().startswith(prefix) and len(s) > len(prefix) and s[len(prefix)] in "\"'":
            s = s[len(prefix):]
            break
    if len(s) >= 6 and s[:3] in ('"""', "'''"):
        return s[3:-3]
    if len(s) >= 2 and s[0] in "\"'`" and s[-1] == s[0]:
        return s[1:-1]
    return s


STRING_TYPES = {"string", "string_literal", "interpreted_string_literal", "raw_string_literal", "template_string",
                "concatenated_string"}


def _string_args(args_node, src: bytes) -> list[str]:
    if args_node is None:
        return []
    out = []
    for ch in args_node.named_children:
        if ch.type in STRING_TYPES:
            out.append(_strip_quotes(_text(ch, src)))
        elif ch.type in ("keyword_argument", "pair"):
            continue
    return out


def _callee(fn_node, src: bytes) -> tuple[str, str]:
    """Return (name, receiver_text) for a call's function node."""
    if fn_node is None:
        return "", ""
    t = fn_node.type
    if t in ("identifier", "field_identifier", "property_identifier"):
        return _text(fn_node, src), ""
    for field_name in ("attribute", "property", "field"):
        f = fn_node.child_by_field_name(field_name)
        if f is not None:
            obj = fn_node.child_by_field_name("object") or fn_node.child_by_field_name("operand")
            return _text(f, src), (_text(obj, src) if obj is not None else "")
    txt = _text(fn_node, src)
    name = re.split(r"[.\s(]", txt.strip())[-1] if txt else ""
    return name, txt.rsplit(".", 1)[0] if "." in txt else ""


def normalize_http_path(raw: str) -> str | None:
    if not raw:
        return None
    s = raw.strip()
    s = re.sub(r"^[a-zA-Z][\w+.-]*://[^/]+", "", s)          # scheme + host
    s = re.sub(r"^(\$\{[^}]*\}|\{[^}]*\})+", "", s)           # leading interpolation (base url)
    if not s.startswith("/"):
        return None
    s = s.split("?")[0].split("#")[0]
    s = re.sub(r"\$\{[^}]*\}|\{[^}]*\}|<[^>]*>|:[A-Za-z_]\w*", "{}", s)
    s = re.sub(r"/+", "/", s).rstrip("/") or "/"
    if " " in s or len(s) > 200:
        return None
    return s


def _looks_like_topic(s: str) -> bool:
    return bool(s) and " " not in s and len(s) <= 120 and bool(re.match(r"^[\w.\-/:]+$", s)) and not s.startswith("/")


# ---------------------------------------------------------------------------
# main entry
# ---------------------------------------------------------------------------

DEF_TYPES = {
    "python": {"function_definition": "function", "class_definition": "class"},
    "javascript": {"function_declaration": "function", "class_declaration": "class", "method_definition": "method",
                   "generator_function_declaration": "function"},
    "typescript": {"function_declaration": "function", "class_declaration": "class", "method_definition": "method",
                   "interface_declaration": "class", "abstract_class_declaration": "class"},
    "go": {"function_declaration": "function", "method_declaration": "method", "type_spec": "class"},
    "java": {"class_declaration": "class", "interface_declaration": "class", "method_declaration": "method",
             "constructor_declaration": "method", "enum_declaration": "class", "record_declaration": "class"},
}
DEF_TYPES["tsx"] = DEF_TYPES["typescript"]
CALL_TYPES = {"call", "call_expression", "method_invocation", "new_expression", "object_creation_expression"}


def parse_source(path: str, source: str, language: str | None = None) -> ParsedFile:
    lang = language or language_for(path)
    pf = ParsedFile(path=path, language=lang or "unknown", lines=source.count("\n") + 1)
    if not lang:
        return pf
    src = source.encode("utf-8", "replace")
    tree = _parser(lang).parse(src)
    _Walker(pf, src, lang).visit(tree.root_node, [], None)
    # file-level SQL scan for string literals not attached to calls is done inside walker
    return pf


class _Walker:
    def __init__(self, pf: ParsedFile, src: bytes, lang: str):
        self.pf, self.src, self.lang = pf, src, lang
        self.defs = DEF_TYPES[lang]
        self.class_route_prefix: dict[str, str] = {}

    # -- symbols -----------------------------------------------------------
    def _def_name(self, node) -> str | None:
        n = node.child_by_field_name("name")
        if n is not None:
            return _text(n, self.src)
        return None

    def _docstring(self, node) -> str:
        if self.lang == "python":
            body = node.child_by_field_name("body")
            if body is not None and body.named_children:
                first = body.named_children[0]
                if first.type == "expression_statement" and first.named_children and first.named_children[0].type == "string":
                    return _strip_quotes(_text(first.named_children[0], self.src)).strip()
            return ""
        prev = node.prev_named_sibling
        if prev is not None and prev.type == "comment":
            txt = _text(prev, self.src)
            return re.sub(r"^\s*(/\*\*?|\*/|\*|//)\s?", "", txt, flags=re.M).strip()
        return ""

    def visit(self, node, scope: list[str], route_ctx: dict | None):
        t = node.type
        new_scope = scope
        if t in self.defs or (t == "variable_declarator" and self.lang in ("javascript", "typescript", "tsx")):
            sym = self._symbol(node, scope)
            if sym:
                self.pf.symbols.append(sym)
                new_scope = sym.qualname.split(".")
                if self.lang == "python" and route_ctx:
                    self._emit_route(route_ctx["method"], route_ctx["path"], node.start_point[0] + 1, sym.qualname)
                if self.lang == "java":
                    self._java_annotations(node, sym, scope)
        if t == "decorated_definition" and self.lang == "python":
            ctx = None
            for dec in node.named_children:
                if dec.type == "decorator":
                    ctx = self._python_decorator(dec, scope) or ctx
            for ch in node.named_children:
                if ch.type != "decorator":
                    self.visit(ch, scope, ctx)
            return
        if t in CALL_TYPES:
            self._call(node, new_scope)
        elif t in ("import_statement", "import_from_statement", "import_declaration", "import_spec"):
            self._import(node, new_scope)
        elif t in STRING_TYPES:
            self._sql(node, new_scope)
        for ch in node.children:
            self.visit(ch, new_scope, None)

    def _symbol(self, node, scope: list[str]) -> Symbol | None:
        t = node.type
        if t == "variable_declarator":
            value = node.child_by_field_name("value")
            if value is None or value.type not in ("arrow_function", "function_expression", "function"):
                return None
            name = self._def_name(node)
            kind = "function"
        else:
            name = self._def_name(node)
            kind = self.defs[t]
            if t == "type_spec":
                tnode = node.child_by_field_name("type")
                if tnode is None or tnode.type not in ("struct_type", "interface_type"):
                    return None
            if t == "method_declaration" and self.lang == "go":
                recv = node.child_by_field_name("receiver")
                if recv is not None:
                    m = re.search(r"\*?\s*([A-Za-z_]\w*)\s*\)?\s*$", _text(recv, self.src).strip("() "))
                    if m:
                        scope = scope + [m.group(1)]
        if not name:
            return None
        if kind == "function" and scope and self.lang in ("python",):
            kind = "method"
        qual = ".".join(scope + [name])
        text = _text(node, self.src)
        first_line = text.splitlines()[0] if text else ""
        return Symbol(name=name, qualname=qual, kind=kind, start=node.start_point[0] + 1, end=node.end_point[0] + 1,
                      docstring=self._docstring(node)[:500], hash=sha(text), signature=first_line[:200])

    # -- calls ----------------------------------------------------------------
    def _call(self, node, scope: list[str]):
        line = node.start_point[0] + 1
        sc = ".".join(scope) or None
        if node.type == "method_invocation":  # java
            name_node = node.child_by_field_name("name")
            obj = node.child_by_field_name("object")
            name = _text(name_node, self.src) if name_node is not None else ""
            recv = _text(obj, self.src) if obj is not None else ""
            args = node.child_by_field_name("arguments")
        elif node.type in ("new_expression", "object_creation_expression"):
            ctor = node.child_by_field_name("constructor") or node.child_by_field_name("type")
            name = _text(ctor, self.src).split(".")[-1].split("<")[0] if ctor is not None else ""
            recv = ""
            args = node.child_by_field_name("arguments")
        else:
            fn = node.child_by_field_name("function")
            name, recv = _callee(fn, self.src)
            args = node.child_by_field_name("arguments")
        if not name:
            return
        strings = _string_args(args, self.src)
        lname = name.lower()
        recv_last = recv.split(".")[-1] if recv else ""
        first = strings[0] if strings else ""
        args_text = _text(args, self.src) if args is not None else ""

        # route definitions: app.get("/x"), router.post("/x"), r.GET("/x"), http.HandleFunc("/x")
        if first.startswith("/") and (
            (lname in HTTP_VERBS and ROUTER_RECEIVERS.search(recv or "")) or
            (name in ("GET", "POST", "PUT", "PATCH", "DELETE")) or
            (name in ("HandleFunc", "Handle") and recv)
        ):
            method = lname.upper() if lname in HTTP_VERBS else ("ANY" if name in ("HandleFunc", "Handle") else name)
            m = re.search(r"\.Methods\(\s*\"(\w+)\"", _text(node.parent, self.src) if node.parent else "")
            if m:
                method = m.group(1).upper()
            self._emit_route(method, first, line, sc)
        # http client calls
        elif (lname in HTTP_VERBS | {"request", "fetch", "exchange", "getforobject", "postforobject", "getforentity"}) and (
            name == "fetch" or CLIENT_RECEIVERS.search(recv_last or recv or "")
        ):
            url = first
            if not url and args is not None and args.named_children:
                url = _text(args.named_children[0], self.src)
            path = normalize_http_path(_strip_quotes(url))
            if path:
                method = lname.upper() if lname in HTTP_VERBS else "ANY"
                mm = re.search(r"method\s*:\s*['\"](\w+)['\"]", args_text)
                if mm:
                    method = mm.group(1).upper()
                if lname == "request" and strings and strings[0].upper() in {v.upper() for v in HTTP_VERBS}:
                    method = strings[0].upper()
                    p2 = normalize_http_path(strings[1]) if len(strings) > 1 else None
                    path = p2 or path
                self.pf.refs.append(Ref("http_client", f"{method} {path}", line, sc, {"method": method, "path": path}))
        # events
        if lname in PUBLISH_CALLS or (lname in ("send", "emit", "write") and BROKER_WORDS.search(recv or "")):
            if _looks_like_topic(first):
                self.pf.refs.append(Ref("publish", first, line, sc))
        elif lname in SUBSCRIBE_CALLS or (lname in ("on", "listen", "subscribe") and BROKER_WORDS.search(recv or "")):
            if _looks_like_topic(first):
                self.pf.refs.append(Ref("subscribe", first, line, sc))
        # feature flags
        if lname in FLAG_CALLS and first and _looks_like_topic(first):
            self.pf.refs.append(Ref("flag", first, line, sc))
        # gRPC stub calls (resolved later against proto rpc names)
        if recv and re.search(r"(stub|client|grpc)", recv_last or recv, re.I) and name[:1].isupper():
            self.pf.refs.append(Ref("grpc_call", name, line, sc, {"receiver": recv}))
        # require("x") in JS
        if name == "require" and first:
            self.pf.refs.append(Ref("import", first, line, sc))
        # plain call reference
        if name not in NOISE_CALLS and len(name) > 1:
            self.pf.refs.append(Ref("call", name, line, sc, {"receiver": recv[:80]} if recv else {}))

    def _emit_route(self, method: str, raw_path: str, line: int, scope: str | None):
        prefix = ""
        if scope and self.lang == "java":
            prefix = self.class_route_prefix.get(scope.split(".")[0], "")
        path = normalize_http_path(prefix.rstrip("/") + "/" + raw_path.lstrip("/") if prefix else raw_path)
        if path:
            self.pf.refs.append(Ref("route", f"{method} {path}", line, scope, {"method": method, "path": path}))

    def _python_decorator(self, dec, scope) -> dict | None:
        call = next((c for c in dec.named_children if c.type == "call"), None)
        if call is None:
            return None
        name, recv = _callee(call.child_by_field_name("function"), self.src)
        args = call.child_by_field_name("arguments")
        strings = _string_args(args, self.src)
        if not strings or not strings[0].startswith("/"):
            # consumers like @consumer("topic") / @subscribe("topic")
            if name.lower() in SUBSCRIBE_CALLS | {"consumer", "listener", "kafka_listener", "on_event"} and strings:
                self.pf.refs.append(Ref("subscribe", strings[0], dec.start_point[0] + 1, ".".join(scope) or None))
            return None
        lname = name.lower()
        if lname in HTTP_VERBS:
            return {"method": lname.upper(), "path": strings[0]}
        if lname in ("route", "api_route", "websocket"):
            m = re.search(r"methods\s*=\s*\[([^\]]*)\]", _text(args, self.src))
            method = "GET"
            if m:
                verbs = re.findall(r"['\"](\w+)['\"]", m.group(1))
                method = verbs[0].upper() if verbs else "GET"
            return {"method": method, "path": strings[0]}
        return None

    def _java_annotations(self, node, sym: Symbol, scope: list[str]):
        mods = next((c for c in node.children if c.type == "modifiers"), None)
        if mods is None:
            return
        for ann in mods.named_children:
            if ann.type not in ("annotation", "marker_annotation"):
                continue
            n = ann.child_by_field_name("name")
            aname = _text(n, self.src) if n is not None else ""
            args = ann.child_by_field_name("arguments")
            strings = _string_args(args, self.src) if args is not None else []
            if args is not None and not strings:
                strings = [_strip_quotes(s) for s in re.findall(r"\"[^\"]*\"", _text(args, self.src))]
            if aname in SPRING_MAPPING:
                path = strings[0] if strings else "/"
                if sym.kind == "class":
                    self.class_route_prefix[sym.name] = path
                else:
                    method = SPRING_MAPPING[aname]
                    mm = re.search(r"RequestMethod\.(\w+)", _text(ann, self.src))
                    if mm:
                        method = mm.group(1).upper()
                    self._emit_route(method, path, sym.start, sym.qualname)
            elif aname in ("KafkaListener", "RabbitListener", "JmsListener", "SqsListener") and strings:
                self.pf.refs.append(Ref("subscribe", strings[0], sym.start, sym.qualname))

    # -- imports ----------------------------------------------------------
    def _import(self, node, scope):
        line = node.start_point[0] + 1
        sc = ".".join(scope) or None
        t = node.type
        if self.lang == "python":
            if t == "import_from_statement":
                mod = node.child_by_field_name("module_name")
                if mod is not None:
                    self.pf.refs.append(Ref("import", _text(mod, self.src), line, sc))
            else:
                for ch in node.named_children:
                    if ch.type in ("dotted_name", "aliased_import"):
                        nm = ch.child_by_field_name("name") if ch.type == "aliased_import" else ch
                        self.pf.refs.append(Ref("import", _text(nm, self.src), line, sc))
        elif self.lang in ("javascript", "typescript", "tsx"):
            srcn = node.child_by_field_name("source")
            if srcn is not None:
                self.pf.refs.append(Ref("import", _strip_quotes(_text(srcn, self.src)), line, sc))
        elif self.lang == "go" and t == "import_spec":
            p = node.child_by_field_name("path")
            if p is not None:
                self.pf.refs.append(Ref("import", _strip_quotes(_text(p, self.src)), line, sc))
        elif self.lang == "java" and t == "import_declaration":
            txt = _text(node, self.src).replace("import", "").replace("static", "").strip(" ;")
            self.pf.refs.append(Ref("import", txt, line, sc))

    # -- SQL in string literals -------------------------------------------
    def _sql(self, node, scope):
        s = _strip_quotes(_text(node, self.src))
        if len(s) < 12 or not SQL_HINT.search(s):
            return
        line = node.start_point[0] + 1
        sc = ".".join(scope) or None
        writes = set(m.group(1).lower() for m in SQL_WRITE.finditer(s))
        for t in writes:
            self.pf.refs.append(Ref("sql_write", t, line, sc))
        for m in SQL_READ.finditer(s):
            t = m.group(1).lower()
            if t not in writes and t not in {"select", "where", "dual"}:
                self.pf.refs.append(Ref("sql_read", t, line, sc))


def parse_file(root: Path, rel: str) -> ParsedFile:
    text = (root / rel).read_text(encoding="utf-8", errors="replace")
    return parse_source(rel, text)
