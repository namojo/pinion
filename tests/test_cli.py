"""Unit tests for :mod:`pinion.cli` — Typer wiring."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pinion import __version__
from pinion.cli import app

runner = CliRunner(mix_stderr=False)


def test_version_flag_prints_version() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert __version__ in result.stdout


def test_help_lists_characterize() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "characterize" in result.stdout


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _plain(text: str) -> str:
    """Strip ANSI escapes and collapse all whitespace to single spaces.

    Typer/Rich help rendering wraps option names across columns with ANSI
    color codes; the wrapping can split a flag like ``--function`` over
    visual cells. CI runners without a TTY render this differently from
    a developer's terminal, so a plain substring check fails on CI and
    passes locally. Normalising lets the test assert on logical content.
    """
    return re.sub(r"\s+", " ", _ANSI_RE.sub("", text))


def test_characterize_help_lists_known_options() -> None:
    result = runner.invoke(app, ["characterize", "--help"])
    assert result.exit_code == 0
    text = _plain(result.stdout)
    for opt in [
        "--function",
        "--out",
        "--coverage-threshold",
        "--max-cases",
        "--max-rounds",
        "--allow-impure",
        "--provider",
        "--model",
        "--json",
        "--quiet",
    ]:
        assert opt in text, f"missing option in help: {opt}"


def test_characterize_missing_file_exits_with_analyzer_code(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pinion should map analyzer failures to exit code 3."""
    # Make sure no real LLM is required — we only need to exercise the
    # analyzer-error path, which fails before any LLM call.
    monkeypatch.setenv("PINION_LLM_PROVIDER", "anthropic")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")

    bogus = tmp_path / "does_not_exist.py"
    result = runner.invoke(
        app,
        ["characterize", str(bogus), "--function", "anything"],
    )
    assert result.exit_code == 3
    assert "AnalyzerError" in result.stderr or "AnalyzerError" in result.stdout


def test_mcp_serve_entry_version(monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    """``pinion-mcp --version`` should print and exit cleanly."""
    from pinion.cli import mcp_serve_entry

    monkeypatch.setattr("sys.argv", ["pinion-mcp", "--version"])
    mcp_serve_entry()
    captured = capsys.readouterr()
    assert __version__ in captured.out
