"""Integration tests for v2 sandbox.execute_method."""

from __future__ import annotations

from pathlib import Path

import pytest

from pinion.models import InputCase, MethodSetup, PostInitCall
from pinion.sandbox import execute_method

FIXTURES = Path(__file__).parent / "fixtures"
CLASS_FIXTURE = FIXTURES / "class_basic.py"


def _case(
    id_: str,
    *,
    setup: MethodSetup,
    args: list | None = None,
    kwargs: dict | None = None,
) -> InputCase:
    return InputCase(
        id=id_,
        args=args or [],
        kwargs=kwargs or {},
        rationale="t",
        expected_category="normal",
        setup=setup,
    )


def test_simple_method_execution() -> None:
    cases = [
        _case(
            "default_bump",
            setup=MethodSetup(
                constructor_args=[],
                constructor_kwargs={"start": 0, "step": 1},
            ),
        ),
    ]
    captures = execute_method(CLASS_FIXTURE, "Counter", "bump", cases)
    assert len(captures) == 1
    cap = captures[0]
    assert cap.exception_type is None
    assert cap.return_value == "1"


def test_method_post_init_chain_runs_in_order() -> None:
    cases = [
        _case(
            "after_reset",
            setup=MethodSetup(
                constructor_kwargs={"start": 5, "step": 2},
                post_init_calls=[PostInitCall(method="reset")],
            ),
        ),
    ]
    captures = execute_method(CLASS_FIXTURE, "Counter", "bump", cases)
    cap = captures[0]
    # after reset, value=0; bump with default by=None -> value+=step (2)
    assert cap.return_value == "2"


def test_method_exception_captured() -> None:
    cases = [
        _case(
            "divide_zero",
            setup=MethodSetup(),
            args=[1, 0],
        ),
    ]
    captures = execute_method(CLASS_FIXTURE, "Counter", "safe_div", cases)
    cap = captures[0]
    assert cap.exception_type is not None
    assert "ZeroDivisionError" in cap.exception_type


def test_method_dataclass() -> None:
    cases = [
        _case(
            "origin_zero",
            setup=MethodSetup(constructor_kwargs={"x": 3.0, "y": 4.0}),
        ),
    ]
    captures = execute_method(CLASS_FIXTURE, "Point", "distance_from_origin", cases)
    cap = captures[0]
    assert cap.return_value == "5.0"


def test_method_pydantic() -> None:
    cases = [
        _case(
            "rect",
            setup=MethodSetup(constructor_kwargs={"width": 4.0, "height": 3.0}),
        ),
    ]
    captures = execute_method(CLASS_FIXTURE, "Box", "area", cases)
    cap = captures[0]
    assert cap.return_value == "12.0"
