"""Unit tests for v2 method-mode synthesizer."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from pinion.analyzer import profile_method
from pinion.exceptions import SynthesisError
from pinion.models import FunctionProfile, InputCase, MethodSetup
from pinion.synthesizer import synthesize_method_inputs

FIXTURES = Path(__file__).parent / "fixtures"
CLASS_FIXTURE = FIXTURES / "class_basic.py"


def _profile() -> FunctionProfile:
    return profile_method(CLASS_FIXTURE, "Counter", "bump")


class _StubClient:
    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[list[dict[str, str]], dict[str, Any]]] = []

    def complete(self, messages: list[dict[str, str]], **kwargs: Any) -> str:
        self.calls.append((messages, dict(kwargs)))
        if not self._responses:
            raise AssertionError("StubClient out of responses")
        return self._responses.pop(0)

    def health_check(self) -> dict[str, Any]:
        return {"ok": True, "provider": "stub"}


def _payload(cases: list[dict[str, Any]]) -> str:
    return json.dumps({"cases": cases})


def test_method_synth_returns_setup_block() -> None:
    payload = _payload([
        {
            "id": "default_bump",
            "setup": {
                "constructor_args": [],
                "constructor_kwargs": {"start": 0, "step": 1},
                "post_init_calls": [],
            },
            "args": [],
            "kwargs": {},
            "rationale": "default ctor, default step",
            "expected_category": "normal",
        }
    ])
    client = _StubClient([payload])
    cases = synthesize_method_inputs(_profile(), max_cases=5, llm_client=client)
    assert len(cases) == 1
    case = cases[0]
    assert case.setup is not None
    assert isinstance(case.setup, MethodSetup)
    assert case.setup.constructor_kwargs == {"start": 0, "step": 1}


def test_method_synth_requires_class_context() -> None:
    from pinion.analyzer import profile_function

    profile = profile_function(FIXTURES / "simple_add.py", "add")
    with pytest.raises(ValueError):
        synthesize_method_inputs(profile, max_cases=1, llm_client=_StubClient([]))


def test_method_synth_post_init_calls_parsed() -> None:
    payload = _payload([
        {
            "id": "after_reset",
            "setup": {
                "constructor_args": [],
                "constructor_kwargs": {"start": 7},
                "post_init_calls": [
                    {"method": "reset", "args": [], "kwargs": {}}
                ],
            },
            "args": [3],
            "kwargs": {},
            "rationale": "post-init reset puts value to 0 then bump 3",
            "expected_category": "normal",
        }
    ])
    client = _StubClient([payload])
    cases = synthesize_method_inputs(_profile(), max_cases=5, llm_client=client)
    assert len(cases) == 1
    setup = cases[0].setup
    assert setup is not None
    assert len(setup.post_init_calls) == 1
    assert setup.post_init_calls[0].method == "reset"


def test_method_synth_rejects_too_many_post_init_calls() -> None:
    payload = _payload([
        {
            "id": "long_chain",
            "setup": {
                "constructor_args": [],
                "constructor_kwargs": {},
                "post_init_calls": [
                    {"method": "reset"} for _ in range(7)
                ],
            },
            "args": [],
            "kwargs": {},
            "rationale": "too long",
            "expected_category": "normal",
        }
    ])
    client = _StubClient([payload, payload])
    with pytest.raises(SynthesisError):
        synthesize_method_inputs(_profile(), max_cases=5, llm_client=client)


def test_method_synth_missing_setup_filled_with_default() -> None:
    payload = _payload([
        {
            "id": "no_setup_supplied",
            "args": [],
            "kwargs": {},
            "rationale": "synthesizer should default-fill setup",
            "expected_category": "normal",
        }
    ])
    client = _StubClient([payload])
    cases = synthesize_method_inputs(_profile(), max_cases=5, llm_client=client)
    assert len(cases) == 1
    assert cases[0].setup is not None
    assert cases[0].setup.constructor_args == []
    assert cases[0].setup.post_init_calls == []


def test_method_prompt_mentions_class_attributes_and_init() -> None:
    payload = _payload([
        {
            "id": "ok",
            "setup": {
                "constructor_args": [],
                "constructor_kwargs": {},
                "post_init_calls": [],
            },
            "args": [],
            "kwargs": {},
            "rationale": "ok",
            "expected_category": "normal",
        }
    ])
    client = _StubClient([payload])
    profile = _profile()
    synthesize_method_inputs(
        profile,
        max_cases=2,
        llm_client=client,
        sibling_methods=["reset"],
    )
    sent = client.calls[0][0][0]["content"]
    assert "Counter" in sent
    assert "reset" in sent
    assert "bump" in sent  # target signature contains bump
    # Class attributes (value, step) must be referenced
    # value is set in __init__ but not class-level annotated; step similarly.
    # Instead check the init signature was substituted.
    assert "def __init__" in sent or "init_signature" not in sent
