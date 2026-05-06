"""Unit tests for :mod:`pinion.coverage_check`."""

from __future__ import annotations

from pathlib import Path

import pytest

from pinion.coverage_check import measure, measure_coverage
from pinion.exceptions import CoverageError
from pinion.models import InputCase

FIXTURES = Path(__file__).parent / "fixtures"


def _case(case_id: str, args: list, kwargs: dict | None = None) -> InputCase:
    return InputCase(
        id=case_id,
        args=args,
        kwargs=kwargs or {},
        rationale="test",
        expected_category="normal",
    )


def test_full_coverage_for_two_cases() -> None:
    cases = [
        _case("normal_pos", [10, 2]),
        _case("exception_zero", [10, 0]),
    ]
    report = measure(FIXTURES / "divide.py", "safe_div", cases, threshold=0.8)
    # Both branches of `if b == 0:` should now be covered.
    assert report.lines_total >= 1
    assert report.lines_covered == report.lines_total
    # Branch metrics are only meaningful if coverage produced arcs; if it
    # did, missing_branches must be empty for full coverage.
    if report.branches_total > 0:
        assert report.branches_covered == report.branches_total
        assert report.missing_branches == []
    assert report.is_sufficient is True
    assert report.threshold == 0.8


def test_partial_coverage_misses_exception_branch() -> None:
    cases = [_case("only_normal", [10, 2])]
    report = measure(FIXTURES / "divide.py", "safe_div", cases, threshold=0.8)
    # We did NOT exercise the b==0 branch — the raise line should be missing.
    assert report.missing_lines, report
    assert report.is_sufficient is False


def test_measure_coverage_alias_matches() -> None:
    cases = [_case("normal_pos", [10, 2])]
    a = measure(FIXTURES / "divide.py", "safe_div", cases, threshold=0.5)
    b = measure_coverage(FIXTURES / "divide.py", "safe_div", cases, threshold=0.5)
    assert a.lines_total == b.lines_total
    assert a.lines_covered == b.lines_covered
    assert a.threshold == b.threshold == 0.5


def test_missing_function_raises() -> None:
    with pytest.raises(CoverageError):
        measure(
            FIXTURES / "divide.py",
            "no_such_function",
            [_case("c", [1, 2])],
            threshold=0.8,
        )


def test_missing_file_raises() -> None:
    with pytest.raises(CoverageError):
        measure(
            FIXTURES / "does_not_exist.py",
            "anything",
            [_case("c", [1, 2])],
            threshold=0.8,
        )
