"""Pytest source-code emitter.

Given a :class:`FunctionProfile` and a list of :class:`BehaviorCapture`
records, render a single self-contained pytest file as a string. The
output is fully deterministic — no LLM, no clock-derived randomness
(only the human-friendly timestamp in the header, which can be opted out
via the ``include_timestamp=False`` flag).

The contract follows ``docs/SPEC.md`` §3.5:

* Header comment naming Pinion + version + source hash + (optional) timestamp.
* One import line for the function under test.
* ``pytest.mark.parametrize`` blocks driving the captures.
* Value, exception, and stdout-bearing cases are emitted with appropriate
  assertion strategies.

The function signature follows the user-mission shape
``emit_pytest(profile, captures, imports=None)`` and accepts SPEC-style
keyword arguments (``cases``, ``coverage``, ``module_import_path``)
to remain compatible with the engine described in SPEC §3.5.
"""

from __future__ import annotations

import ast
import datetime as _dt
import hashlib
import json as _json
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from . import __version__ as _PINION_VERSION
from .exceptions import EmitterError
from .models import (
    BehaviorCapture,
    CoverageReport,
    FunctionProfile,
    InputCase,
    MethodSetup,
)

# ---------------------------------------------------------------------------
# Repr decoding helpers
# ---------------------------------------------------------------------------


def _try_literal_eval(repr_text: str) -> tuple[bool, Any]:
    """Attempt ast.literal_eval on a repr string. Return (ok, value)."""
    if not repr_text:
        return False, None
    try:
        return True, ast.literal_eval(repr_text)
    except (ValueError, SyntaxError, TypeError, MemoryError):
        return False, None


def _exception_class_token(qualified: str | None) -> str:
    """Render an exception type token suitable for pytest.raises.

    BehaviorCapture.exception_type is fully qualified, e.g.
    ``"builtins.ValueError"`` or ``"my_module.MyError"``. For builtins
    we emit the bare name; for non-builtin classes we keep the qualified
    name and rely on the test author to import it (or fall back to the
    string-name match described in §3.5)."""
    if not qualified:
        return "Exception"
    if qualified.startswith("builtins."):
        return qualified[len("builtins.") :]
    # If user-defined, emit the last component; the import is the user's
    # responsibility. We prefer this over an unrooted dotted reference
    # because pytest.raises() takes a class, and qualified.dotted.Name is
    # rarely valid in the test scope without a matching import.
    return qualified.rsplit(".", 1)[-1]


# ---------------------------------------------------------------------------
# Module path inference
# ---------------------------------------------------------------------------


def _infer_module_import(
    profile: FunctionProfile, override: str | None
) -> tuple[str, list[str] | None]:
    """Return (import_module_path, sys_path_extension_dirs).

    If ``override`` is given we trust it. Otherwise we use the file's stem
    as the module name and emit a sys.path bootstrap so the test is
    self-contained even when the target file is not packaged.
    """
    if override:
        return override, None

    p = Path(profile.file_path)
    return p.stem, [str(p.parent)]


# ---------------------------------------------------------------------------
# Body rendering
# ---------------------------------------------------------------------------


_VALID_PY_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _format_python_literal(value: Any) -> str:
    """Render a JSON-decoded value back as a Python source literal.

    Used for InputCase args/kwargs which arrive JSON-shaped (so True/False
    are real booleans, None is real None, lists/dicts are real). repr() is
    a perfectly valid round-trip for these types.
    """
    return repr(value)


def _format_kwargs_call(kwargs: dict[str, Any]) -> str:
    """Render a kwargs mapping as ``name=value`` arguments. Keys must be
    valid Python identifiers; otherwise we fall back to ``**{...}`` form."""
    if not kwargs:
        return ""
    if all(_VALID_PY_IDENT.match(k) for k in kwargs):
        return ", ".join(f"{k}={_format_python_literal(v)}" for k, v in kwargs.items())
    return f"**{_format_python_literal(kwargs)}"


def _format_call(function_name: str, case: InputCase) -> str:
    arg_parts = [_format_python_literal(a) for a in case.args]
    kw_part = _format_kwargs_call(case.kwargs)
    pieces = arg_parts + ([kw_part] if kw_part else [])
    return f"{function_name}({', '.join(pieces)})"


def _expected_value_assertion(call_expr: str, return_value_repr: str) -> list[str]:
    """Render the assertion lines for a value-returning case."""
    ok, decoded = _try_literal_eval(return_value_repr)
    if ok:
        # Emit `assert call(...) == <literal>`. The literal we re-emit via
        # repr() is byte-stable for ast.literal_eval-able values.
        return [f"    assert {call_expr} == {_format_python_literal(decoded)}"]
    # Fallback: compare repr() strings — the original repr is preserved
    # exactly (escaped as a Python string).
    return [
        f"    actual = {call_expr}",
        f"    assert repr(actual) == {_format_python_literal(return_value_repr)}",
    ]


def _exception_assertion(call_expr: str, exception_type: str | None) -> list[str]:
    token = _exception_class_token(exception_type)
    return [
        f"    with pytest.raises({token}):",
        f"        {call_expr}",
    ]


def _stdout_assertion(stdout: str) -> list[str]:
    """Optional capsys-based stdout check appended after the primary assertion."""
    return [
        "    captured = capsys.readouterr()",
        f"    assert captured.out == {_format_python_literal(stdout)}",
    ]


def _render_test_function(
    profile: FunctionProfile,
    case: InputCase,
    capture: BehaviorCapture,
) -> str:
    """Render a single test function for one (case, capture) pair."""
    safe_id = case.id  # already constrained to ^[a-z0-9_]+$ by InputCase
    has_stdout = bool(capture.stdout)
    fixture = "(capsys)" if has_stdout else "()"
    lines: list[str] = []
    lines.append(f"def test_{profile.name}__{safe_id}{fixture}:")
    rationale = case.rationale.replace("\n", " ").strip()
    lines.append(f"    # rationale: {rationale}")
    lines.append(f"    # category : {case.expected_category}")

    call_expr = _format_call(profile.name, case)

    if capture.exception_type:
        lines.extend(_exception_assertion(call_expr, capture.exception_type))
    else:
        lines.extend(_expected_value_assertion(call_expr, capture.return_value))
        if has_stdout:
            lines.extend(_stdout_assertion(capture.stdout))

    if capture.sandbox_violations:
        violations = ", ".join(capture.sandbox_violations)
        lines.append(f"    # NOTE: sandbox violations during capture: {violations}")

    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# v2: method-mode rendering
# ---------------------------------------------------------------------------


def _setup_signature(setup: MethodSetup | None) -> str:
    """Hash a MethodSetup to a stable short signature used as a fixture key."""
    if setup is None:
        return "no_setup"
    blob = _json.dumps(
        setup.model_dump(), sort_keys=True, ensure_ascii=False, default=str
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:10]


def _format_post_init_call(instance_var: str, call_dict: dict) -> str:
    method = call_dict["method"]
    args = call_dict.get("args") or []
    kwargs = call_dict.get("kwargs") or {}
    arg_parts = [_format_python_literal(a) for a in args]
    kw = _format_kwargs_call(kwargs)
    pieces = arg_parts + ([kw] if kw else [])
    return f"{instance_var}.{method}({', '.join(pieces)})"


def _format_constructor_call(class_name: str, setup: MethodSetup) -> str:
    arg_parts = [_format_python_literal(a) for a in setup.constructor_args]
    kw = _format_kwargs_call(setup.constructor_kwargs)
    pieces = arg_parts + ([kw] if kw else [])
    return f"{class_name}({', '.join(pieces)})"


def _render_method_call(method_name: str, case: InputCase) -> str:
    arg_parts = [_format_python_literal(a) for a in case.args]
    kw = _format_kwargs_call(case.kwargs)
    pieces = arg_parts + ([kw] if kw else [])
    return f"instance.{method_name}({', '.join(pieces)})"


def _render_method_imports(
    profile: FunctionProfile,
    extra_imports: Iterable[str] | None,
    module_import_path: str | None,
) -> str:
    """Like :func:`_render_imports` but imports the class instead of the
    function-under-test (the method is invoked on an instance)."""
    assert profile.class_context is not None
    module, syspath_dirs = _infer_module_import(profile, module_import_path)

    blocks: list[str] = ["import pytest"]
    if syspath_dirs:
        blocks.append("import sys")
        for d in syspath_dirs:
            blocks.append(f"sys.path.insert(0, {_format_python_literal(d)})")
    blocks.append(f"from {module} import {profile.class_context.name}")

    if extra_imports:
        for imp in extra_imports:
            stripped = imp.strip()
            if stripped:
                blocks.append(stripped)
    return "\n".join(blocks) + "\n"


def _group_cases_by_setup(
    cases: list[InputCase],
) -> dict[str, list[InputCase]]:
    """Group cases by their setup signature. Cases with identical setup
    blocks are gathered under a shared fixture; setup-less cases (which
    cannot legally appear in method mode) fall under ``"no_setup"``.
    """
    groups: dict[str, list[InputCase]] = {}
    for case in cases:
        sig = _setup_signature(case.setup)
        groups.setdefault(sig, []).append(case)
    return groups


def _render_method_fixture(
    fixture_name: str,
    class_name: str,
    setup: MethodSetup,
) -> str:
    """Render a @pytest.fixture that returns a freshly-built instance with
    the post_init_calls already replayed.
    """
    lines: list[str] = []
    lines.append("@pytest.fixture")
    lines.append(f"def {fixture_name}():")
    lines.append(f"    instance = {_format_constructor_call(class_name, setup)}")
    for call in setup.post_init_calls:
        call_dict = call.model_dump()
        lines.append(f"    {_format_post_init_call('instance', call_dict)}")
    lines.append("    return instance")
    return "\n".join(lines) + "\n"


def _render_method_test_function(
    profile: FunctionProfile,
    case: InputCase,
    capture: BehaviorCapture,
    fixture_name: str,
) -> str:
    """Render a single method-mode test function that consumes the fixture.

    Used only for clean runs and target-method-phase exceptions. Setup-phase
    exceptions are routed to :func:`_render_setup_failure_test` so the
    assertion is on the offending setup call rather than on the (unreached)
    method invocation.
    """
    has_stdout = bool(capture.stdout)
    extra_fixtures = ["capsys"] if has_stdout else []
    fixture_args = ", ".join([fixture_name, *extra_fixtures])
    lines: list[str] = []
    lines.append(
        f"def test_{profile.name}__{case.id}({fixture_args}):"
    )
    rationale = case.rationale.replace("\n", " ").strip()
    lines.append(f"    # rationale: {rationale}")
    lines.append(f"    # category : {case.expected_category}")
    lines.append(f"    instance = {fixture_name}")

    call_expr = _render_method_call(profile.name, case)

    if capture.exception_type:
        lines.extend(_exception_assertion(call_expr, capture.exception_type))
    else:
        lines.extend(_expected_value_assertion(call_expr, capture.return_value))
        if has_stdout:
            lines.extend(_stdout_assertion(capture.stdout))

    if capture.sandbox_violations:
        violations = ", ".join(capture.sandbox_violations)
        lines.append(f"    # NOTE: sandbox violations during capture: {violations}")

    return "\n".join(lines) + "\n"


def _render_setup_failure_test(
    profile: FunctionProfile,
    case: InputCase,
    capture: BehaviorCapture,
) -> str:
    """v2.0.1 — render an inline test for a case whose exception was raised
    during construction or a post_init_call, not the target method itself.

    The assertion targets the offending setup statement directly. This
    produces a faithful pinned test instead of a fixture that errors out
    before the test body runs.
    """
    assert profile.class_context is not None
    assert capture.exception_type is not None
    assert capture.raised_during in {"construction", "post_init"}

    class_name = profile.class_context.name
    setup = case.setup or MethodSetup()
    exc_type = capture.exception_type

    lines: list[str] = []
    lines.append(f"def test_{profile.name}__{case.id}():")
    rationale = case.rationale.replace("\n", " ").strip()
    lines.append(f"    # rationale: {rationale}")
    lines.append(f"    # category : {case.expected_category}")
    lines.append(
        f"    # NOTE: exception raised during {capture.raised_during}, "
        f"not during {profile.name}() itself."
    )

    ctor_expr = _format_constructor_call(class_name, setup)

    if capture.raised_during == "construction":
        lines.extend(_exception_assertion(ctor_expr, exc_type))
        return "\n".join(lines) + "\n"

    # post_init failure path: replay safe setup steps inline, then assert
    # the offending post_init call raises.
    raise_idx = capture.raised_at_index
    if raise_idx is None or raise_idx < 0 or raise_idx >= len(setup.post_init_calls):
        # Defensive: should not happen, but fall back to wrapping the
        # whole sequence in pytest.raises rather than emit broken code.
        lines.append(f"    instance = {ctor_expr}")
        for call in setup.post_init_calls:
            lines.append(f"    {_format_post_init_call('instance', call.model_dump())}")
        lines.extend(_exception_assertion(f"instance.{profile.name}()", exc_type))
        return "\n".join(lines) + "\n"

    lines.append(f"    instance = {ctor_expr}")
    for safe_call in setup.post_init_calls[:raise_idx]:
        lines.append(
            f"    {_format_post_init_call('instance', safe_call.model_dump())}"
        )
    failing_call_dict = setup.post_init_calls[raise_idx].model_dump()
    failing_expr = _format_post_init_call("instance", failing_call_dict)
    lines.extend(_exception_assertion(failing_expr, exc_type))
    return "\n".join(lines) + "\n"


def _render_method_body(
    profile: FunctionProfile,
    cases: list[InputCase],
    captures: list[BehaviorCapture],
) -> str:
    """Render the fixture+test blocks for v2 method mode.

    v2.0.1 — captures whose exception was raised during construction or a
    post_init_call are routed to :func:`_render_setup_failure_test`. Those
    tests are inlined (no shared fixture) because the fixture itself would
    raise before pytest could enter the test body, masking the real error.
    Only clean runs and target-method-phase exceptions consume fixtures.
    """
    assert profile.class_context is not None
    class_name = profile.class_context.name

    case_by_id = {c.id: c for c in cases}

    # Partition captures by phase.
    fixture_captures: list[BehaviorCapture] = []
    inline_captures: list[BehaviorCapture] = []
    for cap in captures:
        if cap.raised_during in {"construction", "post_init"}:
            inline_captures.append(cap)
        else:
            fixture_captures.append(cap)

    # Build fixtures only for cases whose captures consume them.
    fixture_case_ids = {c.input_case_id for c in fixture_captures}
    fixture_cases = [c for c in cases if c.id in fixture_case_ids]
    groups = _group_cases_by_setup(fixture_cases)
    fixture_names: dict[str, str] = {}
    for sig in groups:
        fixture_names[sig] = f"_pinion_{profile.name}_setup_{sig}"

    rendered: list[str] = []

    # Fixtures first (one per unique setup signature among fixture-bound cases).
    for sig, group in groups.items():
        # Use the first case's setup as the canonical recipe; per-case args
        # diverge from the fixture, but the construction recipe is shared.
        setup = group[0].setup or MethodSetup()
        rendered.append(
            _render_method_fixture(
                fixture_name=fixture_names[sig],
                class_name=class_name,
                setup=setup,
            )
        )

    # Inline tests for setup-phase failures (no shared fixture).
    for cap in inline_captures:
        case = case_by_id.get(cap.input_case_id)
        if case is None:
            case = InputCase(
                id=cap.input_case_id,
                args=[],
                kwargs={},
                rationale="no InputCase supplied at emit time",
                expected_category="exception",
                setup=MethodSetup(),
            )
        rendered.append(
            _render_setup_failure_test(
                profile=profile, case=case, capture=cap
            )
        )

    # Fixture-backed tests for clean / method-phase captures.
    for cap in fixture_captures:
        case = case_by_id.get(cap.input_case_id)
        if case is None:
            case = InputCase(
                id=cap.input_case_id,
                args=[],
                kwargs={},
                rationale="no InputCase supplied at emit time",
                expected_category="normal",
                setup=MethodSetup(),
            )
        sig = _setup_signature(case.setup)
        rendered.append(
            _render_method_test_function(
                profile=profile,
                case=case,
                capture=cap,
                fixture_name=fixture_names.get(
                    sig,
                    fixture_names[next(iter(fixture_names))]
                    if fixture_names
                    else f"_pinion_{profile.name}_setup_no_setup",
                ),
            )
        )

    return "\n\n".join(rendered)


# ---------------------------------------------------------------------------
# Header / footer
# ---------------------------------------------------------------------------


def _render_header(
    profile: FunctionProfile,
    coverage: CoverageReport | None,
    include_timestamp: bool,
) -> str:
    ts = (
        _dt.datetime.now(tz=_dt.UTC).isoformat(timespec="seconds")
        if include_timestamp
        else "DETERMINISTIC"
    )
    lines = [
        f"# Generated by Pinion v{_PINION_VERSION} — DO NOT EDIT MANUALLY",
        f"# Target function : {profile.name}",
        f"# Source file     : {profile.file_path}",
        f"# Source SHA-256  : {profile.source_hash}",
        f"# Generated at    : {ts}",
    ]
    if coverage is not None:
        lines.append(
            "# Coverage        : "
            f"lines {coverage.lines_covered}/{coverage.lines_total}, "
            f"branches {coverage.branches_covered}/{coverage.branches_total}, "
            f"sufficient={coverage.is_sufficient}"
        )
    return "\n".join(lines) + "\n"


def _render_footer(coverage: CoverageReport | None) -> str:
    if coverage is None:
        return ""
    if not coverage.missing_lines and not coverage.missing_branches:
        return ""
    parts = ["", "# --- Coverage gaps -----------------------------------------------------"]
    if coverage.missing_lines:
        parts.append(f"# Missing lines    : {coverage.missing_lines}")
    if coverage.missing_branches:
        parts.append(f"# Missing branches : {coverage.missing_branches}")
    return "\n".join(parts) + "\n"


def _render_imports(
    profile: FunctionProfile,
    extra_imports: Iterable[str] | None,
    module_import_path: str | None,
) -> str:
    """Render the import block. Always includes pytest plus the function
    under test; sys.path is extended when the file is not packaged."""
    module, syspath_dirs = _infer_module_import(profile, module_import_path)

    blocks: list[str] = ["import pytest"]
    if syspath_dirs:
        blocks.append("import sys")
        for d in syspath_dirs:
            # Use repr so backslashes, spaces, and quotes are all safe.
            blocks.append(f"sys.path.insert(0, {_format_python_literal(d)})")
    blocks.append(f"from {module} import {profile.name}")

    if extra_imports:
        for imp in extra_imports:
            stripped = imp.strip()
            if stripped:
                blocks.append(stripped)
    return "\n".join(blocks) + "\n"


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def emit_pytest(
    profile: FunctionProfile,
    captures: list[BehaviorCapture],
    imports: list[str] | None = None,
    *,
    cases: list[InputCase] | None = None,
    coverage: CoverageReport | None = None,
    module_import_path: str | None = None,
    include_timestamp: bool = True,
) -> str:
    """Emit a self-contained pytest file as a string.

    Args:
        profile: Static profile produced by :mod:`pinion.analyzer`.
        captures: Behavior captures, one per InputCase (FK via input_case_id).
        imports: Extra import lines verbatim, e.g. ``["from foo import Bar"]``.
        cases: Optional explicit InputCase list. When omitted the emitter
            synthesises minimal placeholders from the captures (args/kwargs
            unknown), which is acceptable only for SPEC-style callers that
            already know the inputs are encoded in the captures' linkage.
            The engine (SPEC §3.5) always supplies ``cases`` explicitly.
        coverage: Optional CoverageReport to surface in header + footer.
        module_import_path: Override for the import statement. When None
            the module is inferred from ``profile.file_path``.
        include_timestamp: When False the header timestamp becomes
            ``"DETERMINISTIC"`` for byte-stable golden tests.

    Returns:
        The full pytest source as a single string ending with newline.

    Raises:
        EmitterError: If a capture references an unknown InputCase id when
            ``cases`` is provided.
    """
    # If cases not provided we cannot fully reconstruct the call shape;
    # require the engine to pass them. This satisfies SPEC §3.5 which
    # passes (profile, cases, captures, coverage). For permissive use we
    # fall back to a minimal stub that still emits sandbox-violation
    # comments — callers that want full assertions must pass cases.
    case_by_id: dict[str, InputCase] = {}
    if cases is not None:
        for c in cases:
            case_by_id[c.id] = c

    # Validate capture/case linkage when cases were provided.
    if case_by_id:
        for cap in captures:
            if cap.input_case_id not in case_by_id:
                raise EmitterError(
                    f"capture references unknown input_case_id={cap.input_case_id!r}"
                )

    is_method_mode = profile.class_context is not None and any(
        c.setup is not None for c in (cases or [])
    )

    parts: list[str] = []
    parts.append(_render_header(profile, coverage, include_timestamp))
    parts.append("")  # blank line
    if is_method_mode:
        parts.append(_render_method_imports(profile, imports, module_import_path))
    else:
        parts.append(_render_imports(profile, imports, module_import_path))
    parts.append("")  # blank line

    if not captures:
        parts.append("# (no behavior captures supplied — generated file is empty)\n")
    elif is_method_mode and cases is not None:
        parts.append(_render_method_body(profile, cases, captures))
    else:
        # Render per-capture test functions (v1 path).
        rendered_blocks: list[str] = []
        for cap in captures:
            case = case_by_id.get(cap.input_case_id)
            if case is None:
                # Build a minimal stand-in when no case is provided. This
                # branch is only used by callers that omit `cases`; they get
                # a no-op stub annotated with the violation list.
                case = InputCase(
                    id=cap.input_case_id,
                    args=[],
                    kwargs={},
                    rationale="no InputCase supplied at emit time",
                    expected_category="normal",
                )
            rendered_blocks.append(_render_test_function(profile, case, cap))
        parts.append("\n\n".join(rendered_blocks))

    footer = _render_footer(coverage)
    if footer:
        parts.append(footer)

    out = "\n".join(parts)
    # Normalize trailing whitespace: ensure exactly one trailing newline.
    return out.rstrip() + "\n"


__all__ = ["emit_pytest"]
