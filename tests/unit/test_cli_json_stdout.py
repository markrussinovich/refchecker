"""``refchecker-webui check --json`` must print only one JSON document on stdout.

``refchecker.core.refchecker`` attaches a root log handler bound to stdout at
import time, so the check path's INFO lines ("Emitting progress: ...") used to
land on stdout ahead of the JSON and break ``json.loads``.
"""

import io
import json
import logging
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_check_json_stdout_is_a_single_json_document(tmp_path):
    # A .bib with no entries runs the real extraction path (and its logging)
    # without any network verification.
    bib = tmp_path / "refs.bib"
    bib.write_text("% no entries\n", encoding="utf-8")

    proc = subprocess.run(
        [sys.executable, "-m", "backend.cli", "check", "--paper", str(bib),
         "--no-llm", "--no-enrich", "--json"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert proc.returncode == 0, proc.stderr
    output = json.loads(proc.stdout)
    assert output["summary"]["total_refs"] == 0
    # The log lines still exist; they just go to stderr.
    assert "Emitting progress" in proc.stderr
    assert "Emitting progress" not in proc.stdout


def test_json_mode_restores_stdout_handlers(monkeypatch):
    from backend import cli
    # Importing the core runs setup_logging(), which drops existing root
    # handlers; do it before adding ours.
    import refchecker.core.refchecker  # noqa: F401

    fake_stdout = io.StringIO()
    monkeypatch.setattr(sys, "stdout", fake_stdout)
    handler = logging.StreamHandler(fake_stdout)
    root = logging.getLogger()
    root.addHandler(handler)
    try:
        with cli._stdout_reserved_for_json() as json_out:
            assert json_out is fake_stdout
            assert handler.stream is sys.stderr
            print("stray print")
            root.warning("stray log")
        assert handler.stream is fake_stdout
    finally:
        root.removeHandler(handler)
    assert fake_stdout.getvalue() == ""


@pytest.mark.parametrize("argv", [["--paper", "x"], []])
def test_non_json_check_does_not_touch_handlers(monkeypatch, argv):
    from backend import cli

    called = []
    monkeypatch.setattr(cli, "_stdout_reserved_for_json",
                        lambda: called.append(True))
    monkeypatch.setattr(cli, "_run_check", lambda args, out: 0)
    args = cli.build_check_parser().parse_args(argv)
    assert cli.run_check(args) == 0
    assert called == []
