"""CLI tests for v2 ``--class`` / ``--method`` / ``--allow-stateful`` flags."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pinion.cli import app

runner = CliRunner(mix_stderr=False)

FIXTURES = Path(__file__).parent / "fixtures"
CLASS_FIXTURE = FIXTURES / "class_basic.py"

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _plain(text: str) -> str:
    """Strip ANSI escapes and normalise whitespace; see test_cli._plain."""
    return re.sub(r"\s+", " ", _ANSI_RE.sub("", text))


def test_help_lists_class_method_flags() -> None:
    result = runner.invoke(app, ["characterize", "--help"])
    assert result.exit_code == 0
    text = _plain(result.stdout)
    for opt in ["--class", "--method", "--allow-stateful"]:
        assert opt in text, f"missing option in help: {opt}"


def test_method_requires_class() -> None:
    result = runner.invoke(
        app,
        [
            "characterize",
            str(CLASS_FIXTURE),
            "--method",
            "bump",
        ],
    )
    assert result.exit_code == 2
    assert "--method requires --class" in (result.stderr + result.stdout)


def test_class_method_invokes_engine_characterize_method(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    def fake_characterize_method(**kwargs):
        captured.update(kwargs)
        from pinion.models import (
            CharacterizationResult,
            CoverageReport,
            FunctionProfile,
        )

        return CharacterizationResult(
            profile=FunctionProfile(
                name="bump",
                file_path=str(CLASS_FIXTURE),
                signature="def bump(by: int | None = None) -> int",
                source="def bump(self, by=None):\n    return 1\n",
                source_hash="x" * 64,
            ),
            input_cases=[],
            captures=[],
            coverage=CoverageReport(),
            pytest_code="# stub\n",
            elapsed_seconds=0.0,
            llm_rounds=0,
        )

    from pinion import engine

    monkeypatch.setattr(engine, "characterize_method", fake_characterize_method)

    result = runner.invoke(
        app,
        [
            "characterize",
            str(CLASS_FIXTURE),
            "--class",
            "Counter",
            "--method",
            "bump",
            "--allow-stateful",
        ],
    )
    assert result.exit_code == 0, result.stderr + result.stdout
    assert captured["class_name"] == "Counter"
    assert captured["method_name"] == "bump"
    assert captured["allow_stateful"] is True


def test_class_only_iterates_methods(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    invocations: list[str] = []

    def fake_characterize_method(**kwargs):
        invocations.append(kwargs["method_name"])
        from pinion.models import (
            CharacterizationResult,
            CoverageReport,
            FunctionProfile,
        )

        return CharacterizationResult(
            profile=FunctionProfile(
                name=kwargs["method_name"],
                file_path=str(CLASS_FIXTURE),
                signature="def x()",
                source="def x():\n    pass\n",
                source_hash="x" * 64,
            ),
            input_cases=[],
            captures=[],
            coverage=CoverageReport(),
            pytest_code="# stub\n",
        )

    from pinion import engine

    monkeypatch.setattr(engine, "characterize_method", fake_characterize_method)

    result = runner.invoke(
        app,
        [
            "characterize",
            str(CLASS_FIXTURE),
            "--class",
            "Counter",
            "--allow-stateful",
        ],
    )
    assert result.exit_code == 0, result.stderr + result.stdout
    # Public methods on Counter: bump, reset, zero, safe_div
    assert "bump" in invocations
    assert "reset" in invocations
    assert "_private" not in invocations
