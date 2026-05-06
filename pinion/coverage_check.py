"""Coverage gate.

Drives the function under test over a list of :class:`InputCase` records
under :mod:`coverage` (programmatic API) and reports per-line + per-branch
coverage restricted to the function's body. See SPEC §3.4.

v1 simplification: we run the function in-process (NOT via the sandbox).
This is justified because we only invoke ``measure`` for pure-candidate
functions (the engine refuses impure targets unless ``--allow-impure`` is
set). If the engine ever hands us an impure target we still measure but
emit a warning — see SPEC §3.4 last sentence.

Public API:

    measure(file_path, function_name, cases, threshold=0.8) -> CoverageReport
    measure_coverage(...)  # alias matching the user-mission name

The two entry points are functionally identical; ``measure`` matches the
SPEC-canonical name and ``measure_coverage`` matches the user-mission name
the runtime engine expects.
"""

from __future__ import annotations

import ast
import importlib.util
import logging
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

try:  # pragma: no cover - exercised only if env is broken
    import coverage as _cov_mod
except Exception as _imp_exc:  # pragma: no cover
    _cov_mod = None
    _COVERAGE_IMPORT_ERROR = _imp_exc
else:
    _COVERAGE_IMPORT_ERROR = None

from .exceptions import CoverageError
from .models import CoverageReport, InputCase

_LOG = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Function-range bookkeeping
# ---------------------------------------------------------------------------


def _function_line_range(
    file_path: Path, function_name: str
) -> tuple[int, int]:
    """Return ``(start_line, end_line)`` (inclusive) of the function body
    as it appears in the file. We use ``end_lineno`` from the FunctionDef
    AST node, which is available in Python 3.8+."""
    try:
        tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))
    except (OSError, SyntaxError) as exc:
        raise CoverageError(f"cannot parse {file_path}: {exc}") from exc

    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == function_name:
            start = node.lineno
            end = node.end_lineno or start
            return start, end
    raise CoverageError(f"function not found for coverage: {function_name}")


# ---------------------------------------------------------------------------
# Module loading
# ---------------------------------------------------------------------------


_MODULE_NAME_PREFIX = "_pinion_target_"


def _load_target(file_path: Path, function_name: str) -> Any:
    """Import the target file as a fresh module and return the function."""
    abs_path = file_path.resolve()
    # Use a unique synthetic module name so repeated calls with different
    # files don't collide in sys.modules. We DO keep it stable per
    # (file_path, function_name) so coverage can see it as the same code
    # object across cases.
    mod_name = f"{_MODULE_NAME_PREFIX}{abs(hash(str(abs_path)))}"
    if mod_name in sys.modules:
        del sys.modules[mod_name]
    spec = importlib.util.spec_from_file_location(mod_name, str(abs_path))
    if spec is None or spec.loader is None:
        raise CoverageError(f"cannot create import spec for {file_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        raise CoverageError(f"target import failed: {exc}") from exc
    if not hasattr(module, function_name):
        raise CoverageError(
            f"function {function_name!r} not present in imported module"
        )
    return getattr(module, function_name)


# ---------------------------------------------------------------------------
# Coverage driver
# ---------------------------------------------------------------------------


@contextmanager
def _measure_session(file_path: Path) -> Iterator[Any]:
    """Yield an active ``coverage.Coverage`` instance with branch=True."""
    if _cov_mod is None:
        raise CoverageError(
            f"coverage.py not importable: {_COVERAGE_IMPORT_ERROR}",
            hint="pip install coverage",
        )
    cov = _cov_mod.Coverage(
        branch=True,
        include=[str(file_path)],
        data_file=None,  # in-memory only
    )
    try:
        cov.start()
    except Exception as exc:
        raise CoverageError(f"coverage start failed: {exc}") from exc
    try:
        yield cov
    finally:
        try:
            cov.stop()
        except Exception:  # pragma: no cover - best effort
            _LOG.warning("coverage.stop failed", exc_info=True)


def _drive(
    func: Any, cases: list[InputCase]
) -> list[tuple[str, BaseException | None]]:
    """Invoke the function for each case. We swallow exceptions so that
    coverage observes the exception-path branches too. Returns a per-case
    log used for debug logging only."""
    results: list[tuple[str, BaseException | None]] = []
    for case in cases:
        try:
            func(*case.args, **case.kwargs)
            results.append((case.id, None))
        except BaseException as exc:  # noqa: BLE001 - intentional broad capture
            results.append((case.id, exc))
    return results


def _filter_to_function(
    items: list[int], start: int, end: int
) -> list[int]:
    return sorted({n for n in items if start <= n <= end})


def _filter_branch_arcs(
    arcs: list[tuple[int, int]], start: int, end: int
) -> list[tuple[int, int]]:
    """Keep arcs where at least one endpoint sits inside the function range.

    coverage.py reports arcs as (from_line, to_line) integers. Negative
    values can appear (entry/exit synthetic nodes); we keep them when
    paired with an in-range counterpart so the engine's missing-branch
    re-prompt still has actionable hints.
    """
    out: list[tuple[int, int]] = []
    seen: set[tuple[int, int]] = set()
    for src_line, dst_line in arcs:
        if (start <= src_line <= end) or (start <= dst_line <= end):
            key = (int(src_line), int(dst_line))
            if key not in seen:
                seen.add(key)
                out.append(key)
    return out


def _summarize(
    cov: Any,
    file_path: Path,
    start: int,
    end: int,
    threshold: float,
) -> CoverageReport:
    """Translate coverage.py's analysis into a CoverageReport."""
    file_str = str(file_path)
    try:
        analysis = cov.analysis2(file_str)
    except Exception as exc:
        raise CoverageError(f"coverage analysis failed: {exc}") from exc

    # analysis2 returns (filename, executable_lines, excluded_lines,
    #                    missing_lines, missing_formatted_str)
    _filename, executable_lines, _excluded, missing_lines, _fmt = analysis
    executable = _filter_to_function(list(executable_lines), start, end)
    missing = _filter_to_function(list(missing_lines), start, end)
    covered_lines = sorted(set(executable) - set(missing))
    lines_total = len(executable)
    lines_covered = len(covered_lines)

    # Branch metrics. coverage.py exposes them through CoverageData.
    # NOTE: ``Analysis.arc_possibilities`` changed from a method to an
    # attribute (a list / set) somewhere in coverage 7.x. We accept both
    # shapes so the gate works across the version range we care about.
    data = cov.get_data()
    arcs_total: list[tuple[int, int]] = []
    arcs_executed: list[tuple[int, int]] = []
    try:
        analyzer = cov._analyze(file_str)  # noqa: SLF001 — no public alternative for arcs
        arc_attr = getattr(analyzer, "arc_possibilities", None)
        if callable(arc_attr):
            arcs_total = list(arc_attr())
        elif arc_attr is not None:
            arcs_total = list(arc_attr)
        executed_attr = data.arcs(file_str)
        # ``arcs`` itself returns ``list[tuple[int, int]] | None``.
        if executed_attr:
            arcs_executed = list(executed_attr)
    except Exception:
        # Fall back to no branch data; not fatal.
        _LOG.debug("coverage branch analysis unavailable", exc_info=True)

    branch_arcs_in_func = _filter_branch_arcs(arcs_total, start, end)
    branch_executed_in_func = set(_filter_branch_arcs(arcs_executed, start, end))
    missing_branches: list[tuple[int, int]] = [
        arc for arc in branch_arcs_in_func if arc not in branch_executed_in_func
    ]
    branches_total = len(branch_arcs_in_func)
    branches_covered = branches_total - len(missing_branches)

    line_ratio = (lines_covered / lines_total) if lines_total else 1.0
    branch_ratio = (
        (branches_covered / branches_total) if branches_total else 1.0
    )
    is_sufficient = (line_ratio >= threshold) and (branch_ratio >= threshold)

    return CoverageReport(
        lines_covered=lines_covered,
        lines_total=lines_total,
        branches_covered=branches_covered,
        branches_total=branches_total,
        missing_lines=missing,
        missing_branches=missing_branches,
        is_sufficient=is_sufficient,
        threshold=threshold,
    )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def measure(
    file_path: Any,
    function_name: str,
    cases: list[InputCase],
    threshold: float = 0.8,
) -> CoverageReport:
    """Measure line + branch coverage of ``function_name`` driven by ``cases``.

    Per SPEC §3.4 this runs in-process and is intended for pure-candidate
    targets only. Raises :class:`CoverageError` on any setup failure.
    """
    path = Path(file_path).expanduser().resolve()
    if not path.is_file():
        raise CoverageError(f"file not found: {path}")
    start, end = _function_line_range(path, function_name)

    # Importing the target inside the measurement session ensures the
    # function's ``def`` line is counted as executed; coverage.py only
    # observes lines that run while it is active.
    with _measure_session(path) as cov:
        func = _load_target(path, function_name)
        _drive(func, cases)

    return _summarize(cov, path, start, end, threshold)


# Mission alias.
def measure_coverage(
    file_path: Any,
    function_name: str,
    inputs: list[InputCase],
    threshold: float = 0.8,
) -> CoverageReport:
    """Alias for :func:`measure` matching the user-mission signature."""
    return measure(file_path, function_name, inputs, threshold=threshold)


# ---------------------------------------------------------------------------
# v2: method coverage
# ---------------------------------------------------------------------------


def _method_line_range(
    file_path: Path, class_name: str, method_name: str
) -> tuple[int, int]:
    """Return the (start, end) lines of a method body inside a class."""
    try:
        tree = ast.parse(
            file_path.read_text(encoding="utf-8"), filename=str(file_path)
        )
    except (OSError, SyntaxError) as exc:
        raise CoverageError(f"cannot parse {file_path}: {exc}") from exc

    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            for member in node.body:
                if (
                    isinstance(member, ast.FunctionDef)
                    and member.name == method_name
                ):
                    start = member.lineno
                    end = member.end_lineno or start
                    return start, end
    raise CoverageError(
        f"method not found for coverage: {class_name}.{method_name}"
    )


def _load_class(file_path: Path, class_name: str) -> Any:
    abs_path = file_path.resolve()
    mod_name = f"{_MODULE_NAME_PREFIX}{abs(hash(str(abs_path)))}"
    if mod_name in sys.modules:
        del sys.modules[mod_name]
    spec = importlib.util.spec_from_file_location(mod_name, str(abs_path))
    if spec is None or spec.loader is None:
        raise CoverageError(f"cannot create import spec for {file_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        raise CoverageError(f"target import failed: {exc}") from exc
    if not hasattr(module, class_name):
        raise CoverageError(
            f"class {class_name!r} not present in imported module"
        )
    return getattr(module, class_name)


def _drive_method(
    cls: Any, method_name: str, cases: list[InputCase]
) -> list[tuple[str, BaseException | None]]:
    results: list[tuple[str, BaseException | None]] = []
    for case in cases:
        setup = case.setup
        try:
            ctor_args = list(setup.constructor_args) if setup else []
            ctor_kwargs = dict(setup.constructor_kwargs) if setup else {}
            instance = cls(*ctor_args, **ctor_kwargs)
            for call in (setup.post_init_calls if setup else []):
                getattr(instance, call.method)(
                    *list(call.args), **dict(call.kwargs)
                )
            target = getattr(instance, method_name, None)
            if target is None:
                target = getattr(cls, method_name, None)
            target(*list(case.args), **dict(case.kwargs))
            results.append((case.id, None))
        except BaseException as exc:  # noqa: BLE001
            results.append((case.id, exc))
    return results


def measure_method(
    file_path: Any,
    class_name: str,
    method_name: str,
    cases: list[InputCase],
    threshold: float = 0.8,
) -> CoverageReport:
    """Measure line + branch coverage of ``class_name.method_name`` driven
    by ``cases``. Each case must carry a populated ``setup``.
    """
    path = Path(file_path).expanduser().resolve()
    if not path.is_file():
        raise CoverageError(f"file not found: {path}")
    start, end = _method_line_range(path, class_name, method_name)

    with _measure_session(path) as cov:
        cls = _load_class(path, class_name)
        _drive_method(cls, method_name, cases)

    return _summarize(cov, path, start, end, threshold)


__all__ = ["measure", "measure_coverage", "measure_method"]
