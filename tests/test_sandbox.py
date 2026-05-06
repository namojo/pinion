"""Unit tests for :mod:`pinion.sandbox` — out-of-process driver behaviour."""

from __future__ import annotations

from pathlib import Path

import pytest

from pinion import sandbox
from pinion.exceptions import SandboxTimeout
from pinion.models import InputCase

FIXTURES = Path(__file__).parent / "fixtures" / "sandbox"


def _case(case_id: str, args: list, kwargs: dict | None = None) -> InputCase:
    return InputCase(
        id=case_id,
        args=args,
        kwargs=kwargs or {},
        rationale="test fixture",
        expected_category="normal",
    )


# ---------------------------------------------------------------------------
# Pure-function happy path
# ---------------------------------------------------------------------------


def test_execute_pure_function_returns_value() -> None:
    cases = [
        _case("normal_basic", [10, 2]),
        _case("normal_negative", [-6, 3]),
    ]
    out = sandbox.execute(
        file_path=str(FIXTURES / "divide.py"),
        function_name="divide",
        cases=cases,
        timeout_seconds=10.0,
    )
    assert len(out) == 2
    by_id = {c.input_case_id: c for c in out}
    assert by_id["normal_basic"].return_value == "5.0"
    assert by_id["normal_basic"].exception_type is None
    assert by_id["normal_negative"].return_value == "-2.0"


def test_execute_captures_exception_path() -> None:
    out = sandbox.execute(
        file_path=str(FIXTURES / "divide.py"),
        function_name="divide",
        cases=[_case("exc_zero_div", [1, 0])],
        timeout_seconds=10.0,
    )
    cap = out[0]
    assert cap.exception_type == "builtins.ZeroDivisionError"
    assert cap.exception_repr is not None
    assert "ZeroDivisionError" in cap.exception_repr
    assert cap.return_value == ""


# ---------------------------------------------------------------------------
# Timeout
# ---------------------------------------------------------------------------


def test_execute_raises_timeout_for_infinite_loop() -> None:
    with pytest.raises(SandboxTimeout):
        sandbox.execute(
            file_path=str(FIXTURES / "sleeper.py"),
            function_name="sleep_forever",
            cases=[_case("infinite", [0])],
            timeout_seconds=1.0,
        )


# ---------------------------------------------------------------------------
# IO blocking
# ---------------------------------------------------------------------------


def test_execute_blocks_network_io() -> None:
    out = sandbox.execute(
        file_path=str(FIXTURES / "networker.py"),
        function_name="fetch",
        cases=[_case("net_attempt", ["http://example.com"])],
        timeout_seconds=10.0,
        mock_io=True,
    )
    cap = out[0]
    # Either an OSError surfaces (preferred), or the stub class raises during
    # __init__. Either way, exception_type must be set and "network" should
    # appear somewhere in the diagnostic surface.
    assert cap.exception_type is not None
    haystack = " ".join(filter(None, [cap.exception_repr, cap.stderr]))
    assert "network" in haystack.lower() or "OSError" in (cap.exception_type or "")


# ---------------------------------------------------------------------------
# Empty input is a no-op
# ---------------------------------------------------------------------------


def test_execute_with_no_cases_returns_empty_list() -> None:
    out = sandbox.execute(
        file_path=str(FIXTURES / "divide.py"),
        function_name="divide",
        cases=[],
    )
    assert out == []


# ---------------------------------------------------------------------------
# Env scrubbing
# ---------------------------------------------------------------------------


def test_build_sandbox_env_uses_whitelist(tmp_path: Path) -> None:
    env = sandbox._build_sandbox_env(  # type: ignore[attr-defined]
        mock_io=True,
        work_dir=tmp_path,
        memory_mb=64,
        timeout_seconds=2.0,
    )
    # Should always have the basics.
    assert "PATH" in env
    assert "HOME" in env
    # PYTHONPATH must include the work_dir for sitecustomize to load.
    assert str(tmp_path) in env["PYTHONPATH"]
    # Should not leak unrelated user env vars.
    assert "AWS_SECRET_ACCESS_KEY" not in env
