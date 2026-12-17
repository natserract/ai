from types import SimpleNamespace

from reviewloop.context.compaction import allocate
from reviewloop.context.redact import find_secrets, redact
from reviewloop.gitutil.diff import parse_diff
from reviewloop.graph.parser import normalize_http_path, parse_source
from reviewloop.knowledge import openspec
from reviewloop.learning.harness import apply_edit, EMPTY
from reviewloop.util import parse_json_loose


def test_parser_python_routes_sql_events():
    src = '''
@app.get("/api/items/{id}")
def get_item(id):
    """Ambil item."""
    rows = db.execute("SELECT * FROM items WHERE id = %s" % id)
    producer.send("item.viewed", {})
    return requests.post(f"{BASE}/api/audit", timeout=2)
'''
    pf = parse_source("a.py", src)
    kinds = {(r.kind, r.name) for r in pf.refs}
    assert ("route", "GET /api/items/{}") in kinds
    assert ("sql_read", "items") in kinds
    assert ("publish", "item.viewed") in kinds
    assert ("http_client", "POST /api/audit") in kinds
    assert pf.symbols[0].docstring == "Ambil item."


def test_parser_ts_go_java():
    ts = parse_source("a.ts", 'export async function f(c){ return axios.get(`${API}/api/v/${c}`) }\nrouter.post("/api/x/:id", h)')
    assert {("http_client", "GET /api/v/{}"), ("route", "POST /api/x/{}")} <= {(r.kind, r.name) for r in ts.refs}
    go = parse_source("a.go", 'package m\nfunc (s *Srv) H() { http.HandleFunc("/api/pay", s.p) }')
    assert go.symbols[0].qualname == "Srv.H"
    java = parse_source("A.java", '@RequestMapping("/api/p")\nclass A { @PostMapping("/{id}") void r(String id){} }')
    assert any(r.name == "POST /api/p/{}" for r in java.refs)


def test_normalize_http_path():
    assert normalize_http_path("https://x.io/api/a/{id}?q=1") == "/api/a/{}"
    assert normalize_http_path("${BASE}/api/a/${id}") == "/api/a/{}"
    assert normalize_http_path("/api/<int:id>/x/") == "/api/{}/x"
    assert normalize_http_path("relative/path") is None


def test_diff_parse():
    d = parse_diff("diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1,2 +1,3 @@\n a\n-b\n+c\n+d\n")
    assert d[0].path == "x.py" and d[0].added == {2: "c", 3: "d"} and d[0].removed == {2: "b"}


def test_redaction():
    text = 'token = "ghp_' + "a" * 36 + '" email budi@acme.co.id api_key="sk_live_' + "x" * 24 + '"'
    assert {k for k, _ in find_secrets(text)} >= {"github-token"}
    out, n = redact(text)
    assert "ghp_" not in out and "budi@acme.co.id" not in out and n >= 2
    assert not find_secrets('password = os.environ["X"]')


def test_budget_allocation_redistributes():
    alloc = allocate(1000, {"diff": .5, "graph": .2, "spec": .1, "discussion": .1, "business": .1},
                     {"diff": 900, "graph": 50, "spec": 0, "discussion": 0, "business": 0})
    assert alloc["graph"] == 50 and alloc["diff"] > 500 and sum(alloc.values()) <= 1000


def test_json_loose():
    assert parse_json_loose('ok:\n```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json_loose('blah {"b": [1,2]} trailing') == {"b": [1, 2]}


def test_openspec_roundtrip_and_archive(tmp_path):
    ws = SimpleNamespace(openspec_dir=tmp_path / "openspec")
    spec = openspec.Spec("voucher", "Voucher", "Diskon", [openspec.Requirement(
        "Batas diskon", "The system SHALL cap discounts.", [openspec.Scenario("over cap", ["- **WHEN** x", "- **THEN** y"])])])
    openspec.write_spec(ws, spec)
    back = openspec.read_spec(ws, "voucher")
    assert back.requirements[0].name == "Batas diskon" and back.requirements[0].scenarios[0].when == ["x"]
    d = openspec.Delta("voucher", added=[openspec.Requirement("Merchant cap", "SHALL apply merchant cap")],
                       removed=["Batas diskon"])
    openspec.write_change(ws, "c1", proposal="## Why\nx", deltas=[d])
    assert openspec.changes_in_paths(["openspec/changes/c1/proposal.md", "src/a.py"]) == ["c1"]
    touched = openspec.archive_change(ws, "c1")
    assert ("voucher", "merchant-cap") in touched
    names = [r.name for r in openspec.read_spec(ws, "voucher").requirements]
    assert names == ["Merchant cap"]
    assert openspec.read_change(ws, "c1").archived


def test_harness_edits():
    h = apply_edit(EMPTY, {"op": "suppress", "skill": "s", "category": "c", "path_glob": "tests/*", "reason": "r"})
    h = apply_edit(h, {"op": "add_rule", "skill": "s", "text": "t"})
    h = apply_edit(h, {"op": "set_min_confidence", "skill": "s", "value": 0.7})
    assert h["suppress"][0]["path_glob"] == "tests/*" and h["skills"]["s"] == {"rules": ["t"], "min_confidence": 0.7}
    assert EMPTY["suppress"] == []
