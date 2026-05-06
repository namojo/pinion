"""Unit tests for :mod:`pinion.analyzer`."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from pinion.analyzer import IMPURE_PREFIXES, profile_function
from pinion.exceptions import AnalyzerError

FIXTURES = Path(__file__).parent / "fixtures"


def test_simple_add_profile() -> None:
    profile = profile_function(FIXTURES / "simple_add.py", "add")
    assert profile.name == "add"
    assert profile.signature == "def add(a: int, b: int = 0) -> int"
    assert profile.type_hints == {"a": "int", "b": "int", "return": "int"}
    assert profile.docstring == "Return the sum of two ints."
    assert profile.is_pure_candidate is True
    assert profile.called_externals == []
    assert profile.branch_count == 0
    assert len(profile.args) == 2
    assert profile.args[0].name == "a"
    assert profile.args[0].default is None
    assert profile.args[1].default == "0"
    # source_hash must be SHA-256 of source field
    assert (
        profile.source_hash
        == hashlib.sha256(profile.source.encode("utf-8")).hexdigest()
    )


def test_branchy_branch_count_and_externals() -> None:
    profile = profile_function(FIXTURES / "branchy.py", "classify")
    # if + elif*2 + else (else has no branch node) → if + 2 nested ifs + 1 inner if
    # Python represents elif chains as nested If nodes inside else bodies, so we
    # expect at least 4 branch-bearing nodes (the outermost + three nested).
    assert profile.branch_count >= 4
    assert profile.is_pure_candidate is True
    assert "ValueError" in profile.called_externals  # raise ValueError(...)


def test_impure_function_flagged() -> None:
    profile = profile_function(FIXTURES / "impure_io.py", "read_first_line")
    assert profile.is_pure_candidate is False
    # at least one of the externals must be in the impure prefix set
    impure_hits = [
        e for e in profile.called_externals
        if e.split(".", 1)[0] in IMPURE_PREFIXES or e == "open"
    ]
    assert impure_hits, profile.called_externals


def test_class_method_rejected() -> None:
    with pytest.raises(AnalyzerError) as ei:
        profile_function(FIXTURES / "with_class.py", "method_inside")
    assert "class method" in str(ei.value).lower()


def test_top_level_alongside_class_ok() -> None:
    profile = profile_function(FIXTURES / "with_class.py", "top_level")
    assert profile.name == "top_level"
    assert profile.is_pure_candidate is True


def test_async_function_rejected() -> None:
    with pytest.raises(AnalyzerError) as ei:
        profile_function(FIXTURES / "async_only.py", "fetch_thing")
    assert "async" in str(ei.value).lower()


def test_function_not_found() -> None:
    with pytest.raises(AnalyzerError) as ei:
        profile_function(FIXTURES / "simple_add.py", "no_such_function")
    assert "not found" in str(ei.value).lower()


def test_file_not_found() -> None:
    with pytest.raises(AnalyzerError) as ei:
        profile_function(FIXTURES / "does_not_exist.py", "anything")
    assert "file not found" in str(ei.value).lower()


def test_signature_with_kwargs_only(tmp_path: Path) -> None:
    src = tmp_path / "kwd.py"
    src.write_text(
        "def f(a, *args, b: str = 'x', **kwargs):\n    return a\n",
        encoding="utf-8",
    )
    profile = profile_function(src, "f")
    # Must contain *args, keyword-only b, and **kwargs in correct order
    sig = profile.signature
    assert "*args" in sig
    assert "b: str" in sig and "= 'x'" in sig
    assert "**kwargs" in sig
    kinds = [a.kind for a in profile.args]
    assert kinds == ["positional", "var_positional", "keyword", "var_keyword"]
