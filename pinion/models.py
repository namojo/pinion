"""Pydantic V2 data models — the contract for every Pinion module.

These models are the single source of truth for input/output schemas. All
modules (analyzer, synthesizer, sandbox, coverage_check, emitter, engine, mcp_server)
import from here. Do not duplicate field definitions elsewhere.

All models use ``extra="forbid"`` to catch typos and stale fields early.

See ``docs/SPEC.md`` §4 for the canonical field tables.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr

# ---------------------------------------------------------------------------
# Argument / signature description
# ---------------------------------------------------------------------------


class ArgSpec(BaseModel):
    """One parameter of the function under test, in structured form."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., description="Parameter name as it appears in the signature.")
    annotation: str | None = Field(
        default=None,
        description='Stringified type annotation, e.g. "int", "list[str]", or None.',
    )
    default: str | None = Field(
        default=None,
        description="repr() of the default value, or None if the parameter has none.",
    )
    kind: Literal["positional", "keyword", "var_positional", "var_keyword"] = Field(
        default="positional",
        description=(
            "Parameter kind. 'var_positional' is *args, 'var_keyword' is **kwargs."
        ),
    )


# ---------------------------------------------------------------------------
# Static profile of the target function
# ---------------------------------------------------------------------------


class ClassProfile(BaseModel):
    """Deterministic static profile of a class for v2 method-mode synthesis.

    Built by :mod:`pinion.analyzer.profile_class`. Carries just enough to let
    the synthesizer construct an instance and the sandbox execute methods.
    Pinion v1 never produces this; v1 callers see ``FunctionProfile`` only.
    """

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., description="Class name as it appears in the source file.")
    init_signature: str = Field(
        default="def __init__(self)",
        description=(
            "Reconstructed __init__ signature string. For dataclass / pydantic "
            "models without an explicit __init__ this falls back to the synthesised "
            "signature derived from class-level annotated attributes."
        ),
    )
    init_args: list[ArgSpec] = Field(
        default_factory=list,
        description=(
            "Structured argument specs for __init__ (excluding `self`). For "
            "dataclasses / pydantic models without an explicit __init__ these "
            "are derived from annotated class-level attributes."
        ),
    )
    instance_attributes: dict[str, str] = Field(
        default_factory=dict,
        description=(
            "Map of class-level annotated attributes (name -> annotation string). "
            "Used by the synthesizer prompt to suggest instance state."
        ),
    )
    base_classes: list[str] = Field(
        default_factory=list,
        description="Dotted names of base classes as they appear in the class header.",
    )
    is_dataclass: bool = Field(
        default=False,
        description="True iff the class is decorated with @dataclass(es.dataclass).",
    )
    is_pydantic: bool = Field(
        default=False,
        description=(
            "True iff the class inherits from a pydantic BaseModel by simple name "
            "match (BaseModel / pydantic.BaseModel)."
        ),
    )
    can_construct_safely: bool = Field(
        default=True,
        description=(
            "Heuristic: True iff __init__ does not call any impure prefix or "
            "mutate global state in v2's analyzer judgement. v2.0 is conservative "
            "and uses the same impure-prefix set as the function profiler."
        ),
    )


class FunctionProfile(BaseModel):
    """Deterministic static profile of a single Python function under test.

    Built by :mod:`pinion.analyzer` from a file path + function name. Contains
    everything the synthesizer needs to reason about inputs without re-parsing.
    """

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., description="Function name (top-level identifier).")
    file_path: str = Field(..., description="Absolute path to the source .py file.")
    signature: str = Field(
        ...,
        description='Reconstructed signature string, e.g. "def add(a: int, b: int = 0) -> int".',
    )
    type_hints: dict[str, str] = Field(
        default_factory=dict,
        description='Map of parameter name to annotation string. Return is keyed "return".',
    )
    docstring: str | None = Field(
        default=None,
        description="Raw docstring with original newlines, or None.",
    )
    source: str = Field(..., description="Full function source as a string.")
    args: list[ArgSpec] = Field(
        default_factory=list,
        description="Structured parameter specs in declaration order.",
    )
    branch_count: int = Field(
        default=0,
        ge=0,
        description=(
            "Count of branching AST nodes (If, For, While, Try, With, BoolOp, IfExp, Match) "
            "found inside the function body."
        ),
    )
    called_externals: list[str] = Field(
        default_factory=list,
        description='Dotted names of external calls, e.g. ["math.sqrt", "os.path.join"].',
    )
    is_pure_candidate: bool = Field(
        default=True,
        description=(
            "True iff no called_externals match the configured impure prefix set "
            "(os, sys, socket, requests, urllib, httpx, subprocess, open, sqlite3, ...)."
        ),
    )
    source_hash: str = Field(
        ...,
        description="Hex SHA-256 of `source`. Used as a cache key (v2).",
    )
    class_context: ClassProfile | None = Field(
        default=None,
        description=(
            "v2: When set, this profile describes a method on a class. The "
            "synthesizer must produce a `setup` block per InputCase. None for "
            "v1 top-level functions."
        ),
    )
    bound_kind: Literal["function", "method", "classmethod", "staticmethod"] = Field(
        default="function",
        description=(
            "v2: kind of the underlying callable. v1 always reports 'function'. "
            "'method' = regular instance method, 'classmethod' / 'staticmethod' "
            "= explicitly decorated."
        ),
    )


# ---------------------------------------------------------------------------
# Synthesized input case
# ---------------------------------------------------------------------------


class PostInitCall(BaseModel):
    """A single state-mutating method invocation applied after construction.

    Used inside :class:`MethodSetup` to describe instance-state shaping
    sequences before the target method is invoked. Order is significant.
    """

    model_config = ConfigDict(extra="forbid")

    method: str = Field(
        ...,
        min_length=1,
        description="Name of the method to invoke on the freshly-constructed instance.",
    )
    args: list[Any] = Field(
        default_factory=list,
        description="Positional arguments for the post-init call.",
    )
    kwargs: dict[str, Any] = Field(
        default_factory=dict,
        description="Keyword arguments for the post-init call.",
    )


class MethodSetup(BaseModel):
    """v2: instance-construction recipe for one input case.

    The sandbox driver constructs the class with ``constructor_args`` /
    ``constructor_kwargs`` and then replays each :class:`PostInitCall` in
    order before invoking the target method.
    """

    model_config = ConfigDict(extra="forbid")

    constructor_args: list[Any] = Field(
        default_factory=list,
        description="Positional arguments forwarded to the class constructor.",
    )
    constructor_kwargs: dict[str, Any] = Field(
        default_factory=dict,
        description="Keyword arguments forwarded to the class constructor.",
    )
    post_init_calls: list[PostInitCall] = Field(
        default_factory=list,
        description=(
            "Ordered list of post-construction method calls applied to the "
            "instance before the target method runs. Capped at 5 in v2.0."
        ),
        max_length=5,
    )


class InputCase(BaseModel):
    """One synthesized input scenario produced by the LLM and validated.

    ``args`` and ``kwargs`` together describe how the function will be called
    in the sandbox. ``rationale`` is the LLM's explanation, kept for the
    emitter to embed as a comment in the generated pytest file.
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(
        ...,
        min_length=1,
        max_length=60,
        pattern=r"^[a-z0-9_]+$",
        description=(
            "Stable case ID. ASCII snake_case. Used as the pytest parametrize id "
            "and as a foreign key to BehaviorCapture.input_case_id."
        ),
    )
    args: list[Any] = Field(
        default_factory=list,
        description="Positional arguments, JSON-serializable.",
    )
    kwargs: dict[str, Any] = Field(
        default_factory=dict,
        description="Keyword arguments, JSON-serializable.",
    )
    rationale: str = Field(
        ...,
        min_length=1,
        description="One-sentence explanation of why this case matters.",
    )
    expected_category: Literal["normal", "boundary", "exception"] = Field(
        ...,
        description="LLM-assigned category. Used by the emitter to group tests visually.",
    )
    setup: MethodSetup | None = Field(
        default=None,
        description=(
            "v2: instance construction recipe. Required for class-method "
            "characterization (FunctionProfile.class_context is not None); "
            "must be None for v1 top-level functions."
        ),
    )


# ---------------------------------------------------------------------------
# Behavior capture from the sandbox
# ---------------------------------------------------------------------------


class BehaviorCapture(BaseModel):
    """Observed behavior from running one ``InputCase`` in the sandbox.

    Either ``return_value`` is populated (normal/boundary path) OR
    ``exception_type``/``exception_repr`` are populated (exception path).
    A capture can be both empty if the sandbox itself failed before invoking
    the function — in that case ``sandbox_violations`` lists the cause.
    """

    model_config = ConfigDict(extra="forbid")

    input_case_id: str = Field(
        ...,
        description="Foreign key to InputCase.id.",
    )
    returncode: int = Field(
        default=0,
        description="Exit code of the sandbox subprocess. 0 means clean.",
    )
    stdout: str = Field(
        default="",
        description="Last 4KB of subprocess stdout.",
    )
    stderr: str = Field(
        default="",
        description="Last 4KB of subprocess stderr.",
    )
    return_value: str = Field(
        default="",
        description="repr() of the function return value (truncated to 4KB), empty on exception.",
    )
    exception_type: str | None = Field(
        default=None,
        description='Fully qualified exception class, e.g. "builtins.ValueError", or None.',
    )
    exception_repr: str | None = Field(
        default=None,
        description="repr() of the raised exception object, or None.",
    )
    elapsed_seconds: float = Field(
        default=0.0,
        ge=0.0,
        description="Wall-clock time for this case.",
    )
    sandbox_violations: list[str] = Field(
        default_factory=list,
        description=(
            'Detected violations such as "timeout", "network_blocked", "memory_limit", '
            '"crash". Empty when the case ran cleanly.'
        ),
    )
    raised_during: Literal["none", "construction", "post_init", "method"] = Field(
        default="none",
        description=(
            "v2.0.1: which phase of the method-mode sequence raised the captured "
            "exception. 'construction' = __init__ raised, 'post_init' = a "
            "post_init_calls entry raised, 'method' = the target method raised, "
            "'none' = clean run or v1 function-mode capture (no setup phases)."
        ),
    )
    raised_at_index: int | None = Field(
        default=None,
        description=(
            "v2.0.1: 0-based index into MethodSetup.post_init_calls when "
            "raised_during=='post_init'. None for other phases."
        ),
    )


# ---------------------------------------------------------------------------
# Coverage report
# ---------------------------------------------------------------------------


class CoverageReport(BaseModel):
    """Line + branch coverage measurement for the function under test.

    Computed by :mod:`pinion.coverage_check`. ``is_sufficient`` collapses the
    two ratios into a single gate decision used by the engine to decide
    whether another synthesis round is needed.
    """

    model_config = ConfigDict(extra="forbid")

    lines_covered: int = Field(default=0, ge=0)
    lines_total: int = Field(default=0, ge=0)
    branches_covered: int = Field(default=0, ge=0)
    branches_total: int = Field(default=0, ge=0)
    missing_lines: list[int] = Field(
        default_factory=list,
        description="Line numbers in the function body that were not executed.",
    )
    missing_branches: list[tuple[int, int]] = Field(
        default_factory=list,
        description="(from_line, to_line) arcs that were not taken.",
    )
    is_sufficient: bool = Field(
        default=False,
        description="True iff line ratio >= threshold AND branch ratio >= threshold.",
    )
    threshold: float = Field(
        default=0.8,
        ge=0.0,
        le=1.0,
        description="Coverage threshold used to compute is_sufficient.",
    )


# ---------------------------------------------------------------------------
# Final result envelope
# ---------------------------------------------------------------------------


class CharacterizationResult(BaseModel):
    """End-to-end result of one characterization cycle.

    Returned by :func:`pinion.engine.characterize` and by the MCP
    ``characterize_function`` tool. Self-contained: a caller can persist this
    and replay the scenario without re-reading the source file.
    """

    model_config = ConfigDict(extra="forbid")

    profile: FunctionProfile = Field(..., description="Static profile of the target.")
    input_cases: list[InputCase] = Field(
        ...,
        description="Final accepted input set across all synthesis rounds.",
    )
    captures: list[BehaviorCapture] = Field(
        ...,
        description="One capture per input_case, in the same order.",
    )
    coverage: CoverageReport = Field(..., description="Final coverage measurement.")
    pytest_code: str = Field(
        ...,
        description="Emitted pytest source. Self-contained, ready to write to disk.",
    )
    output_path: str | None = Field(
        default=None,
        description='Path the pytest file was written to. None if the caller did not set --out.',
    )
    elapsed_seconds: float = Field(
        default=0.0,
        ge=0.0,
        description="Total cycle wall-clock seconds.",
    )
    llm_rounds: int = Field(
        default=1,
        ge=0,
        description="Number of synthesis rounds executed (>=1 unless synthesis was skipped).",
    )


# ---------------------------------------------------------------------------
# LLM provider configuration
# ---------------------------------------------------------------------------


class LLMProviderConfig(BaseModel):
    """Configuration for the LLM backend.

    Built by :func:`pinion.providers.build_config_from_env` from environment
    variables, but constructible directly for tests. ``api_key`` is wrapped
    in :class:`~pydantic.SecretStr` so it never appears in repr / logs.
    """

    model_config = ConfigDict(extra="forbid")

    provider: Literal[
        "anthropic", "openai", "gemini", "ollama", "enterprise-gateway"
    ] = Field(
        default="anthropic",
        description=(
            "Provider selector. Five providers supported: "
            "anthropic (Claude), openai (ChatGPT), gemini (Google AI Studio), "
            "ollama (local), enterprise-gateway (wired but inactive by default)."
        ),
    )
    model: str = Field(
        default="claude-sonnet-4-5",
        description="Model identifier. Resolved against the provider in providers.py.",
    )
    api_base: str | None = Field(
        default=None,
        description="Override base URL for OpenAI-compatible endpoints (Ollama, gateway).",
    )
    api_key: SecretStr | None = Field(
        default=None,
        description="API key. Loaded from env per provider; never logged.",
    )
    max_retries: int = Field(
        default=2,
        ge=0,
        le=10,
        description="LiteLLM retry count on transient failures.",
    )
    temperature: float = Field(
        default=0.2,
        ge=0.0,
        le=2.0,
        description="LLM sampling temperature. Low for reproducibility.",
    )


__all__ = [
    "ArgSpec",
    "BehaviorCapture",
    "CharacterizationResult",
    "ClassProfile",
    "CoverageReport",
    "FunctionProfile",
    "InputCase",
    "LLMProviderConfig",
    "MethodSetup",
    "PostInitCall",
]
