"""End-to-end tests for ``engine.characterize_method`` with a mock LLM."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from pinion import engine
from pinion.exceptions import AnalyzerError

FIXTURES = Path(__file__).parent / "fixtures"
CLASS_FIXTURE = FIXTURES / "class_basic.py"


class _FakeLLM:
    """Programmable LLM client returning canned responses in order."""

    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.calls: list[Any] = []

    def complete(self, messages: list[dict[str, str]], **kwargs: Any) -> str:
        self.calls.append((messages, kwargs))
        if not self._responses:
            raise AssertionError("FakeLLM out of responses")
        return self._responses.pop(0)

    def health_check(self) -> dict[str, Any]:
        return {"ok": True, "provider": "fake"}


def _payload(cases: list[dict[str, Any]]) -> str:
    return json.dumps({"cases": cases})


def test_engine_characterize_method_happy_path(tmp_path: Path) -> None:
    cases_payload = _payload([
        {
            "id": "default_bump",
            "setup": {
                "constructor_args": [],
                "constructor_kwargs": {"start": 0, "step": 1},
                "post_init_calls": [],
            },
            "args": [],
            "kwargs": {},
            "rationale": "default ctor and step",
            "expected_category": "normal",
        },
        {
            "id": "explicit_by",
            "setup": {
                "constructor_args": [],
                "constructor_kwargs": {"start": 0, "step": 1},
                "post_init_calls": [],
            },
            "args": [5],
            "kwargs": {},
            "rationale": "explicit by argument",
            "expected_category": "normal",
        },
    ])
    llm = _FakeLLM([cases_payload])
    out = tmp_path / "test_bump_pinned.py"
    result = engine.characterize_method(
        file_path=str(CLASS_FIXTURE),
        class_name="Counter",
        method_name="bump",
        max_cases=5,
        coverage_threshold=0.8,
        max_rounds=1,
        allow_stateful=True,  # bump mutates self.value
        output_path=str(out),
        llm_client=llm,
    )
    assert len(result.input_cases) == 2
    assert all(c.setup is not None for c in result.input_cases)
    assert result.captures[0].return_value == "1"
    assert result.captures[1].return_value == "5"
    assert out.exists()
    text = out.read_text()
    assert "@pytest.fixture" in text
    assert "Counter(" in text
    assert "instance.bump" in text


def test_engine_method_refuses_stateful_by_default() -> None:
    llm = _FakeLLM([])
    with pytest.raises(AnalyzerError) as ei:
        engine.characterize_method(
            file_path=str(CLASS_FIXTURE),
            class_name="Counter",
            method_name="bump",
            allow_stateful=False,
            llm_client=llm,
        )
    assert "stateful" in str(ei.value).lower() or "mutate" in str(ei.value).lower()


def test_engine_method_pure_dataclass() -> None:
    cases_payload = _payload([
        {
            "id": "pythagoras",
            "setup": {
                "constructor_args": [],
                "constructor_kwargs": {"x": 3.0, "y": 4.0},
                "post_init_calls": [],
            },
            "args": [],
            "kwargs": {},
            "rationale": "3-4-5 triangle",
            "expected_category": "normal",
        },
    ])
    llm = _FakeLLM([cases_payload])
    result = engine.characterize_method(
        file_path=str(CLASS_FIXTURE),
        class_name="Point",
        method_name="distance_from_origin",
        max_cases=2,
        max_rounds=1,
        llm_client=llm,
    )
    assert result.captures[0].return_value == "5.0"
    # The dataclass needs no allow_stateful — distance_from_origin is read-only.
    assert "Point(" in result.pytest_code
