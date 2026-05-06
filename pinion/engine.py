"""End-to-end orchestration of one characterization cycle.

This module glues the deterministic pieces (analyzer, sandbox, coverage,
emitter) and the LLM-dependent piece (synthesizer) together. It is the
single entry point for both the CLI and the MCP tool layer.

See ``docs/SPEC.md`` §2.2 (data flow) and §3.6 (public API).

Design notes:

* Imports of ``pinion.analyzer``, ``pinion.synthesizer``, etc. are *lazy*
  (inside :func:`characterize`). This decouples this module from
  core-builder's modules during parallel development; if those files don't
  exist yet, this module still imports cleanly.
* The function never raises on coverage shortfall — it returns a result with
  ``coverage.is_sufficient = False``. The caller (CLI/MCP) decides what to
  do with that. Domain exceptions (analyzer/synthesizer/sandbox/emitter
  errors) propagate.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any

from .exceptions import EmitterError, SynthesisError
from .models import (
    BehaviorCapture,
    CharacterizationResult,
    CoverageReport,
    FunctionProfile,
    InputCase,
    LLMProviderConfig,
)

logger = logging.getLogger(__name__)


def characterize(
    file_path: str,
    function_name: str,
    max_cases: int = 10,
    coverage_threshold: float = 0.8,
    max_rounds: int = 3,
    allow_impure: bool = False,
    output_path: str | None = None,
    config: LLMProviderConfig | None = None,
    llm_client: Any | None = None,
) -> CharacterizationResult:
    """Run one full characterization cycle for a single function.

    Args:
        file_path: Path to a .py file.
        function_name: Top-level function name to characterize.
        max_cases: Max input cases per synthesis round.
        coverage_threshold: Line + branch coverage gate to stop early.
        max_rounds: Hard cap on LLM synthesis rounds.
        allow_impure: When False, refuse non-pure-candidate functions.
        output_path: When set, write the emitted pytest file here.
        config: Optional explicit provider config; otherwise built from env.
        llm_client: Optional preconstructed client (duck-typed). Useful for
            tests that want to inject a fake. When None, a fresh
            :class:`~pinion.llm_client.LLMClient` is built from ``config``
            (or env).

    Returns:
        A fully populated :class:`CharacterizationResult`. Coverage may be
        below the threshold; that is not an error.
    """

    # Lazy imports: see module docstring rationale.
    from . import analyzer, coverage_check, emitter, sandbox, synthesizer
    from .exceptions import AnalyzerError
    from .llm_client import LLMClient

    cycle_start = time.perf_counter()

    # ---- [1] profile -----------------------------------------------------
    profile: FunctionProfile = analyzer.profile_function(file_path, function_name)

    if not profile.is_pure_candidate and not allow_impure:
        raise AnalyzerError(
            f"function {function_name!r} is not a pure candidate "
            f"(externals: {profile.called_externals}). "
            "Pass allow_impure=True to opt in.",
            hint=(
                "v1 cannot guarantee correctness for impure functions. "
                "Use --allow-impure (CLI) or allow_impure=true (MCP) to override."
            ),
        )

    # ---- LLM client setup ------------------------------------------------
    if llm_client is None:
        llm_client = LLMClient(config=config)

    # ---- [2..5] synthesis loop ------------------------------------------
    accepted_cases: list[InputCase] = []
    accepted_captures: list[BehaviorCapture] = []
    coverage: CoverageReport = CoverageReport(threshold=coverage_threshold)
    rounds_run = 0
    last_missing: list[tuple[int, int]] = []

    for round_idx in range(1, max_rounds + 1):
        rounds_run = round_idx
        logger.info(
            "synth round %d/%d for %s (missing_branches=%d, accepted=%d)",
            round_idx,
            max_rounds,
            function_name,
            len(last_missing),
            len(accepted_cases),
        )
        new_cases = synthesizer.synthesize_inputs(
            profile=profile,
            max_cases=max_cases,
            llm_client=llm_client,
            missing_branches=last_missing,
            previous_attempts=accepted_cases,
        )

        if not new_cases:
            if not accepted_cases:
                raise SynthesisError(
                    "LLM produced zero valid input cases.",
                    hint="Check the LLM provider and the synth prompt template.",
                )
            break

        # ---- [3] sandbox execute ---------------------------------------
        round_captures = sandbox.execute(
            file_path=profile.file_path,
            function_name=function_name,
            cases=new_cases,
        )
        accepted_cases.extend(new_cases)
        accepted_captures.extend(round_captures)

        # ---- [4] coverage measure --------------------------------------
        coverage = coverage_check.measure(
            file_path=profile.file_path,
            function_name=function_name,
            cases=accepted_cases,
            threshold=coverage_threshold,
        )
        last_missing = list(coverage.missing_branches)

        if coverage.is_sufficient:
            break

    # ---- [6] emit --------------------------------------------------------
    try:
        pytest_code = emitter.emit_pytest(
            profile=profile,
            cases=accepted_cases,
            captures=accepted_captures,
            coverage=coverage,
        )
    except EmitterError:
        raise
    except Exception as exc:  # noqa: BLE001 — wrap unexpected failures
        raise EmitterError(
            f"emitter failed: {type(exc).__name__}: {exc}",
            hint="Check the emitter template and the FunctionProfile shape.",
        ) from exc

    # ---- [7] persist + return -------------------------------------------
    written_path: str | None = None
    if output_path:
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(pytest_code)
        written_path = str(out)

    elapsed = time.perf_counter() - cycle_start

    return CharacterizationResult(
        profile=profile,
        input_cases=accepted_cases,
        captures=accepted_captures,
        coverage=coverage,
        pytest_code=pytest_code,
        output_path=written_path,
        elapsed_seconds=elapsed,
        llm_rounds=rounds_run,
    )


# ---------------------------------------------------------------------------
# v2: characterize a class method
# ---------------------------------------------------------------------------


def _instance_state_is_mutated(profile: FunctionProfile) -> bool:
    """Detect whether the target method writes to ``self.<attr>``.

    Used by ``characterize_method`` to gate the ``--allow-stateful`` flag.
    Returns True iff the method body contains an Attribute assignment
    rooted at the first positional argument (typically ``self``).
    """
    import ast as _ast

    try:
        tree = _ast.parse(profile.source)
    except SyntaxError:
        return False
    # The source is the method def itself.
    if not tree.body:
        return False
    fn = tree.body[0]
    if not isinstance(fn, _ast.FunctionDef):
        return False
    # Recover the leading param name (self/cls) from the original AST args.
    receiver = "self" if profile.bound_kind == "method" else "cls"
    for child in _ast.walk(fn):
        if isinstance(child, (_ast.Assign, _ast.AugAssign)):
            targets = (
                child.targets if isinstance(child, _ast.Assign) else [child.target]
            )
            for tgt in targets:
                if (
                    isinstance(tgt, _ast.Attribute)
                    and isinstance(tgt.value, _ast.Name)
                    and tgt.value.id == receiver
                ):
                    return True
    return False


def characterize_method(
    file_path: str,
    class_name: str,
    method_name: str,
    max_cases: int = 10,
    coverage_threshold: float = 0.8,
    max_rounds: int = 3,
    allow_impure: bool = False,
    allow_stateful: bool = False,
    output_path: str | None = None,
    config: LLMProviderConfig | None = None,
    llm_client: Any | None = None,
) -> CharacterizationResult:
    """Run one full characterization cycle for a class method.

    Args:
        file_path: Path to a .py file containing the class.
        class_name: Class name in that file.
        method_name: Method name on the class.
        max_cases: Max input cases per synthesis round.
        coverage_threshold: Coverage gate.
        max_rounds: Max LLM synthesis rounds.
        allow_impure: As in v1; refuse impure methods unless True.
        allow_stateful: When False, refuses methods that mutate instance
            attributes (so generated tests run on freshly-built instances).
        output_path: Optional file path to write the emitted pytest.
        config / llm_client: Same semantics as :func:`characterize`.

    Returns:
        A fully populated :class:`CharacterizationResult` with method-mode
        ``InputCase.setup`` blocks and method-mode pytest output.
    """
    from . import analyzer, coverage_check, emitter, sandbox, synthesizer
    from .exceptions import AnalyzerError
    from .llm_client import LLMClient

    cycle_start = time.perf_counter()

    profile: FunctionProfile = analyzer.profile_method(
        file_path, class_name, method_name
    )

    if not profile.is_pure_candidate and not allow_impure:
        raise AnalyzerError(
            f"method {class_name!r}.{method_name!r} is not a pure candidate "
            f"(externals: {profile.called_externals}). "
            "Pass allow_impure=True to opt in.",
            hint=(
                "v2.0 cannot guarantee correctness for methods touching IO. "
                "Use --allow-impure (CLI) or allow_impure=true (MCP)."
            ),
        )

    if not allow_stateful and _instance_state_is_mutated(profile):
        raise AnalyzerError(
            f"method {class_name!r}.{method_name!r} mutates instance "
            f"attributes; pass allow_stateful=True to opt in.",
            hint=(
                "Without --allow-stateful Pinion only characterizes methods "
                "on freshly-constructed instances."
            ),
        )

    sibling_methods = [
        m for m in analyzer.list_class_methods(file_path, class_name)
        if m != method_name
    ]

    if llm_client is None:
        llm_client = LLMClient(config=config)

    accepted_cases: list[InputCase] = []
    accepted_captures: list[BehaviorCapture] = []
    coverage: CoverageReport = CoverageReport(threshold=coverage_threshold)
    rounds_run = 0
    last_missing: list[tuple[int, int]] = []

    for round_idx in range(1, max_rounds + 1):
        rounds_run = round_idx
        logger.info(
            "method synth round %d/%d for %s.%s (missing_branches=%d, accepted=%d)",
            round_idx,
            max_rounds,
            class_name,
            method_name,
            len(last_missing),
            len(accepted_cases),
        )
        new_cases = synthesizer.synthesize_method_inputs(
            profile=profile,
            max_cases=max_cases,
            llm_client=llm_client,
            missing_branches=last_missing,
            previous_attempts=accepted_cases,
            sibling_methods=sibling_methods,
        )
        if not new_cases:
            if not accepted_cases:
                raise SynthesisError(
                    "LLM produced zero valid input cases for method.",
                    hint="Check the LLM provider and the method synth prompt.",
                )
            break

        round_captures = sandbox.execute_method(
            file_path=profile.file_path,
            class_name=class_name,
            method_name=method_name,
            cases=new_cases,
        )
        accepted_cases.extend(new_cases)
        accepted_captures.extend(round_captures)

        coverage = coverage_check.measure_method(
            file_path=profile.file_path,
            class_name=class_name,
            method_name=method_name,
            cases=accepted_cases,
            threshold=coverage_threshold,
        )
        last_missing = list(coverage.missing_branches)

        if coverage.is_sufficient:
            break

    try:
        pytest_code = emitter.emit_pytest(
            profile=profile,
            cases=accepted_cases,
            captures=accepted_captures,
            coverage=coverage,
        )
    except EmitterError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise EmitterError(
            f"emitter failed: {type(exc).__name__}: {exc}",
            hint="Check the emitter template and the FunctionProfile shape.",
        ) from exc

    written_path: str | None = None
    if output_path:
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(pytest_code)
        written_path = str(out)

    elapsed = time.perf_counter() - cycle_start

    return CharacterizationResult(
        profile=profile,
        input_cases=accepted_cases,
        captures=accepted_captures,
        coverage=coverage,
        pytest_code=pytest_code,
        output_path=written_path,
        elapsed_seconds=elapsed,
        llm_rounds=rounds_run,
    )


__all__ = ["characterize", "characterize_method"]
