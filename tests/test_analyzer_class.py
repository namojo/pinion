"""Unit tests for v2 analyzer class / method profiling."""

from __future__ import annotations

from pathlib import Path

import pytest

from pinion.analyzer import (
    list_class_methods,
    profile_class,
    profile_method,
)
from pinion.exceptions import AnalyzerError

FIXTURES = Path(__file__).parent / "fixtures"
CLASS_FIXTURE = FIXTURES / "class_basic.py"


# ---------------------------------------------------------------------------
# profile_class
# ---------------------------------------------------------------------------


def test_profile_plain_class() -> None:
    profile = profile_class(CLASS_FIXTURE, "Counter")
    assert profile.name == "Counter"
    assert profile.is_dataclass is False
    assert profile.is_pydantic is False
    assert profile.can_construct_safely is True
    assert "self" not in [a.name for a in profile.init_args]
    init_arg_names = [a.name for a in profile.init_args]
    assert init_arg_names == ["start", "step"]
    assert profile.init_signature.startswith("def __init__(self,")


def test_profile_dataclass_synth_init() -> None:
    profile = profile_class(CLASS_FIXTURE, "Point")
    assert profile.is_dataclass is True
    assert profile.is_pydantic is False
    # Annotated attributes captured in declaration order
    assert list(profile.instance_attributes.keys()) == ["x", "y"]
    assert profile.instance_attributes["x"] == "float"
    # Synthesised init exposes attributes as keyword args
    init_arg_names = [a.name for a in profile.init_args]
    assert init_arg_names == ["x", "y"]
    # Default for y comes through
    y_spec = next(a for a in profile.init_args if a.name == "y")
    assert y_spec.default == "0.0"


def test_profile_pydantic_class() -> None:
    profile = profile_class(CLASS_FIXTURE, "Box")
    assert profile.is_pydantic is True
    assert "BaseModel" in profile.base_classes or any(
        b.endswith("BaseModel") for b in profile.base_classes
    )
    assert {a.name for a in profile.init_args} == {"width", "height"}


def test_profile_class_refuses_abc() -> None:
    with pytest.raises(AnalyzerError) as ei:
        profile_class(CLASS_FIXTURE, "_AbstractThing")
    assert "abstract" in str(ei.value).lower()


def test_profile_class_refuses_metaclass() -> None:
    with pytest.raises(AnalyzerError) as ei:
        profile_class(CLASS_FIXTURE, "_MetaUser")
    assert "metaclass" in str(ei.value).lower()


def test_profile_class_not_found() -> None:
    with pytest.raises(AnalyzerError):
        profile_class(CLASS_FIXTURE, "NoSuchClass")


# ---------------------------------------------------------------------------
# profile_method
# ---------------------------------------------------------------------------


def test_profile_method_basic() -> None:
    profile = profile_method(CLASS_FIXTURE, "Counter", "bump")
    assert profile.name == "bump"
    assert profile.bound_kind == "method"
    assert profile.class_context is not None
    assert profile.class_context.name == "Counter"
    # self is dropped
    assert [a.name for a in profile.args] == ["by"]
    # branchy method has at least one branch
    assert profile.branch_count >= 1


def test_profile_method_classmethod() -> None:
    profile = profile_method(CLASS_FIXTURE, "Counter", "zero")
    assert profile.bound_kind == "classmethod"
    # cls is dropped from args
    assert "cls" not in [a.name for a in profile.args]


def test_profile_method_staticmethod() -> None:
    profile = profile_method(CLASS_FIXTURE, "Counter", "safe_div")
    assert profile.bound_kind == "staticmethod"
    assert [a.name for a in profile.args] == ["a", "b"]


def test_profile_method_not_found() -> None:
    with pytest.raises(AnalyzerError):
        profile_method(CLASS_FIXTURE, "Counter", "nope")


def test_profile_method_class_context_safe() -> None:
    profile = profile_method(CLASS_FIXTURE, "Point", "distance_from_origin")
    assert profile.class_context is not None
    assert profile.class_context.is_dataclass is True
    # Method on a dataclass with synthesised init
    assert profile.bound_kind == "method"


def test_list_class_methods_filters_private() -> None:
    methods = list_class_methods(CLASS_FIXTURE, "Counter")
    assert "bump" in methods
    assert "reset" in methods
    assert "_private" not in methods
