import importlib.util
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load_make_demo():
    spec = importlib.util.spec_from_file_location("make_demo", ROOT / "examples" / "make_demo.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def demo(tmp_path, monkeypatch):
    """Fresh two-repo demo workspace, offline provider, isolated DB."""
    from reviewloop import db as dbmod

    dbmod._DBS.clear()
    monkeypatch.setenv("RL_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("RL_OFFLINE", "1")
    monkeypatch.setenv("RL_USER", "tester")
    for var in ("GITHUB_TOKEN", "GH_TOKEN", "SLACK_TOKEN", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    root = tmp_path / "ws"
    _load_make_demo().main(str(root))
    from reviewloop.scaffold import init_workspace

    init_workspace(root)
    from reviewloop.config import load_workspace

    ws = load_workspace(root)
    ws.config["security"]["use_osv_api"] = False
    ws.config["security"]["epss_kev"] = False
    return ws


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout
