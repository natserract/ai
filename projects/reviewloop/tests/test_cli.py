"""CLI entry point: credentials file and error reporting."""
import os

import pytest

from reviewloop import cli


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(os, "environ", os.environ.copy())
    for var in ("RL_OFFLINE", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "GITHUB_TOKEN"):
        os.environ.pop(var, None)
    home = tmp_path / "home"
    home.mkdir()
    os.environ["RL_HOME"] = str(home)
    monkeypatch.chdir(tmp_path)
    return home


@pytest.fixture()
def run(monkeypatch):
    """Run a CLI command and return the environment it saw."""
    def _run():
        seen = {}
        monkeypatch.setattr(cli, "cmd_metrics", lambda args: seen.update(os.environ))
        cli.main(["metrics"])
        return seen
    return _run


@pytest.mark.parametrize("line, value", [
    ("GEMINI_API_KEY=abc", "abc"),
    ("export GEMINI_API_KEY=abc", "abc"),
    ("GEMINI_API_KEY = 'a #b'  # note", "a #b"),
    ('GEMINI_API_KEY="abc"', "abc"),
    ("GEMINI_API_KEY=a#b=c  # note", "a#b=c"),
    ("GEMINI_API_KEY=", None),
    ("GEMINI_API_KEY=   # note", None),
    ("# GEMINI_API_KEY=abc", None),
])
def test_env_file_is_loaded(home, run, line, value):
    (home / ".env").write_text(line + "\n")
    assert run().get("GEMINI_API_KEY") == value


def test_exported_variable_wins(home, run):
    (home / ".env").write_text("GEMINI_API_KEY=file\n")
    os.environ["GEMINI_API_KEY"] = "exported"
    assert run()["GEMINI_API_KEY"] == "exported"


def test_project_env_file_is_ignored(home, run, tmp_path):
    (tmp_path / ".env").write_text("GEMINI_API_KEY=app-secret\n")
    assert "GEMINI_API_KEY" not in run()


@pytest.mark.parametrize("provider, argv, message", [
    ("gemini", ["scan", "--pr", "1"], "GEMINI_API_KEY"),
    ("gemni", ["scan", "--pr", "1"], "gemni"),
    ("offline", ["scan", "--pr", "1", "--repo", "nope"], "nope"),
])
def test_user_errors_have_no_traceback(home, tmp_path, provider, argv, message):
    (tmp_path / ".reviewloop").mkdir()
    (tmp_path / ".reviewloop" / "config.yaml").write_text(f"llm: {{provider: {provider}}}\n")
    with pytest.raises(SystemExit) as e:
        cli.main(argv)
    assert e.value.code.startswith("error: ") and message in e.value.code


def test_bugs_keep_their_traceback(home, monkeypatch):
    def boom(args):
        raise RuntimeError("bug")
    monkeypatch.setattr(cli, "cmd_metrics", boom)
    with pytest.raises(RuntimeError, match="bug"):
        cli.main(["metrics"])
