"""Unit tests for :mod:`pinion.synthesizer`.

Uses a hand-rolled mock implementing :class:`LLMClientProtocol`. Verifies:

* JSON extraction from clean and fenced responses
* InputCase validation (invalid items are dropped, not fatal)
* Retry-on-parse-failure behavior (one extra attempt with strict prompt)
* SynthesisError on persistent failure
* Default temperature/max_tokens propagated to the client
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from pinion.analyzer import profile_function
from pinion.exceptions import SynthesisError
from pinion.models import FunctionProfile, InputCase
from pinion.synthesizer import (
    DEFAULT_MAX_TOKENS,
    DEFAULT_TEMPERATURE,
    synthesize_inputs,
)

FIXTURES = Path(__file__).parent / "fixtures"


def _profile() -> FunctionProfile:
    return profile_function(FIXTURES / "simple_add.py", "add")


class _StubClient:
    """Minimal LLMClientProtocol implementation. Returns canned responses
    in order; records every call for later assertions."""

    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[list[dict[str, str]], dict[str, Any]]] = []

    def complete(self, messages: list[dict[str, str]], **kwargs: Any) -> str:
        self.calls.append((messages, dict(kwargs)))
        if not self._responses:
            raise AssertionError("StubClient ran out of canned responses")
        return self._responses.pop(0)

    def health_check(self) -> dict[str, Any]:
        return {"ok": True, "provider": "stub"}


def _canned_payload(cases: list[dict[str, Any]]) -> str:
    return json.dumps({"cases": cases})


def test_clean_json_response_returns_cases() -> None:
    payload = _canned_payload([
        {
            "id": "normal_two_positives",
            "args": [1, 2],
            "kwargs": {},
            "rationale": "smallest happy path",
            "expected_category": "normal",
        }
    ])
    client = _StubClient([payload])
    cases = synthesize_inputs(_profile(), max_cases=5, llm_client=client)
    assert len(cases) == 1
    assert isinstance(cases[0], InputCase)
    assert cases[0].id == "normal_two_positives"
    # Defaults forwarded.
    _, kwargs = client.calls[0]
    assert kwargs["temperature"] == DEFAULT_TEMPERATURE
    assert kwargs["max_tokens"] == DEFAULT_MAX_TOKENS


def test_fenced_json_is_extracted() -> None:
    inner = _canned_payload([
        {
            "id": "normal_basic",
            "args": [3, 4],
            "kwargs": {},
            "rationale": "ordinary integer pair",
            "expected_category": "normal",
        }
    ])
    fenced = "Sure! Here you go:\n```json\n" + inner + "\n```\nDone."
    client = _StubClient([fenced])
    cases = synthesize_inputs(_profile(), max_cases=5, llm_client=client)
    assert len(cases) == 1
    assert cases[0].args == [3, 4]


def test_invalid_case_is_skipped_not_fatal() -> None:
    payload = _canned_payload([
        {  # invalid: id has uppercase
            "id": "BAD ID",
            "args": [],
            "kwargs": {},
            "rationale": "x",
            "expected_category": "normal",
        },
        {  # valid
            "id": "ok_case",
            "args": [1],
            "kwargs": {"b": 2},
            "rationale": "fine",
            "expected_category": "normal",
        },
    ])
    client = _StubClient([payload])
    cases = synthesize_inputs(_profile(), max_cases=5, llm_client=client)
    assert [c.id for c in cases] == ["ok_case"]


def test_max_cases_truncates() -> None:
    payload = _canned_payload([
        {
            "id": f"case_{i}",
            "args": [i],
            "kwargs": {},
            "rationale": "x",
            "expected_category": "normal",
        }
        for i in range(10)
    ])
    client = _StubClient([payload])
    cases = synthesize_inputs(_profile(), max_cases=3, llm_client=client)
    assert [c.id for c in cases] == ["case_0", "case_1", "case_2"]


def test_invalid_json_triggers_retry_then_succeeds() -> None:
    bad = "I'll think about this..."  # no JSON at all
    good = _canned_payload([
        {
            "id": "retry_ok",
            "args": [9],
            "kwargs": {},
            "rationale": "retry path works",
            "expected_category": "normal",
        }
    ])
    client = _StubClient([bad, good])
    cases = synthesize_inputs(_profile(), max_cases=5, llm_client=client)
    assert len(cases) == 1
    assert cases[0].id == "retry_ok"
    # Two LLM calls: first failed, second succeeded.
    assert len(client.calls) == 2
    # Second prompt must contain the strict reminder.
    second_prompt = client.calls[1][0][0]["content"]
    assert "valid JSON only" in second_prompt or "retry" in second_prompt.lower()


def test_persistent_invalid_json_raises() -> None:
    client = _StubClient(["nope, not json", "still not json"])
    with pytest.raises(SynthesisError):
        synthesize_inputs(_profile(), max_cases=5, llm_client=client)
    assert len(client.calls) == 2  # initial + 1 retry


def test_zero_valid_cases_after_retry_raises() -> None:
    bad_payload = _canned_payload([
        {
            "id": "BAD",
            "args": [],
            "kwargs": {},
            "rationale": "x",
            "expected_category": "normal",
        }
    ])
    client = _StubClient([bad_payload, bad_payload])
    with pytest.raises(SynthesisError):
        synthesize_inputs(_profile(), max_cases=5, llm_client=client)


def test_missing_branches_and_previous_attempts_in_prompt() -> None:
    payload = _canned_payload([
        {
            "id": "branch_zero",
            "args": [0],
            "kwargs": {},
            "rationale": "covers zero branch",
            "expected_category": "boundary",
        }
    ])
    client = _StubClient([payload])
    prev = [
        InputCase(
            id="prev_one",
            args=[1, 2],
            kwargs={},
            rationale="round-1 case",
            expected_category="normal",
        )
    ]
    synthesize_inputs(
        _profile(),
        max_cases=5,
        llm_client=client,
        missing_branches=[(3, 4), (5, 6)],
        previous_attempts=prev,
    )
    sent = client.calls[0][0][0]["content"]
    assert "[3, 4]" in sent or "(3, 4)" in sent
    assert "prev_one" in sent
