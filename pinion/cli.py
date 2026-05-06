"""Pinion command-line interface (Typer).

Two entry points are wired in ``pyproject.toml``:

* ``pinion`` -> ``pinion.cli:app`` (with ``characterize`` subcommand).
* ``pinion-mcp`` -> ``pinion.cli:mcp_serve_entry`` (FastMCP stdio server).

CLI exit codes follow SPEC §6.1 / §9. The CLI never crashes on a domain
exception — it converts it to an exit code and a stderr message.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path

import typer

from . import __version__
from .exceptions import (
    AnalyzerError,
    CoverageError,
    EmitterError,
    LLMConfigError,
    PinionError,
    SandboxError,
    SynthesisError,
)


# ---------------------------------------------------------------------------
# Typer app
# ---------------------------------------------------------------------------


app = typer.Typer(
    name="pinion",
    help="AI-powered characterization (regression) test generator for legacy Python.",
    no_args_is_help=True,
    add_completion=False,
)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"pinion {__version__}")
        raise typer.Exit(code=0)


@app.callback()
def _root(
    version: bool = typer.Option(  # noqa: B008
        False,
        "--version",
        callback=_version_callback,
        is_eager=True,
        help="Show version and exit.",
    ),
) -> None:
    """Pinion — AI-powered characterization test generator."""


# ---------------------------------------------------------------------------
# `pinion characterize`
# ---------------------------------------------------------------------------


@app.command("characterize")
def characterize_cmd(
    file: Path = typer.Argument(  # noqa: B008
        ...,
        exists=False,  # let the analyzer raise a clean error if missing
        readable=False,
        help="Python file containing the target function.",
    ),
    function: str | None = typer.Option(  # noqa: B008
        None,
        "--function",
        "-f",
        help="Target function name. If omitted, runs against all pure top-level functions.",
    ),
    class_name: str | None = typer.Option(  # noqa: B008
        None,
        "--class",
        help="v2: Target class name. Combine with --method to characterize one method, or use alone to characterize all public methods.",
    ),
    method: str | None = typer.Option(  # noqa: B008
        None,
        "--method",
        help="v2: Target method name (requires --class).",
    ),
    out: Path | None = typer.Option(  # noqa: B008
        None,
        "--out",
        "-o",
        help="Where to write the generated pytest file. Default: stdout.",
    ),
    coverage_threshold: float = typer.Option(  # noqa: B008
        0.8,
        "--coverage-threshold",
        min=0.0,
        max=1.0,
        help="Coverage threshold (line + branch).",
    ),
    max_cases: int = typer.Option(  # noqa: B008
        10,
        "--max-cases",
        min=1,
        help="Max input cases per synthesis round.",
    ),
    max_rounds: int = typer.Option(  # noqa: B008
        3,
        "--max-rounds",
        min=1,
        help="Max LLM synthesis rounds.",
    ),
    allow_impure: bool = typer.Option(  # noqa: B008
        False,
        "--allow-impure",
        help="Opt in to functions flagged as impure by the analyzer.",
    ),
    allow_stateful: bool = typer.Option(  # noqa: B008
        False,
        "--allow-stateful",
        help="v2: Opt in to methods that mutate instance attributes.",
    ),
    provider: str | None = typer.Option(  # noqa: B008
        None,
        "--provider",
        help="Override PINION_LLM_PROVIDER for this run.",
    ),
    model: str | None = typer.Option(  # noqa: B008
        None,
        "--model",
        help="Override PINION_LLM_MODEL for this run.",
    ),
    json_out: bool = typer.Option(  # noqa: B008
        False,
        "--json",
        help="Emit a JSON CharacterizationResult to stdout instead of pytest code.",
    ),
    quiet: bool = typer.Option(  # noqa: B008
        False,
        "--quiet",
        help="Suppress non-essential logging.",
    ),
) -> None:
    """Generate characterization tests for a single function or a whole module."""

    _configure_logging(quiet=quiet)

    if method and not class_name:
        typer.echo(
            "[pinion] error: --method requires --class", err=True
        )
        raise typer.Exit(code=2)

    if provider:
        os.environ["PINION_LLM_PROVIDER"] = provider
    if model:
        os.environ["PINION_LLM_MODEL"] = model

    # Lazy-import engine so `--help` / `--version` don't pull heavy deps.
    from . import engine

    try:
        if class_name and method:
            result = engine.characterize_method(
                file_path=str(file),
                class_name=class_name,
                method_name=method,
                max_cases=max_cases,
                coverage_threshold=coverage_threshold,
                max_rounds=max_rounds,
                allow_impure=allow_impure,
                allow_stateful=allow_stateful,
                output_path=str(out) if out else None,
            )
            _emit_result(result, json_out=json_out, out=out)
        elif class_name and not method:
            from . import analyzer

            try:
                method_names = analyzer.list_class_methods(str(file), class_name)
            except PinionError as exc:
                _die(exc, exit_code=3)
                return
            results = []
            for mname in method_names:
                try:
                    res = engine.characterize_method(
                        file_path=str(file),
                        class_name=class_name,
                        method_name=mname,
                        max_cases=max_cases,
                        coverage_threshold=coverage_threshold,
                        max_rounds=max_rounds,
                        allow_impure=allow_impure,
                        allow_stateful=allow_stateful,
                        output_path=(
                            str(out / f"test_{class_name}_{mname}_pinned.py")
                            if out
                            else None
                        ),
                    )
                    results.append(res)
                except PinionError as exc:
                    typer.echo(
                        f"[skip] {class_name}.{mname}: {type(exc).__name__}: {exc}",
                        err=True,
                    )
            if json_out:
                typer.echo(
                    json.dumps(
                        [r.model_dump(mode="json") for r in results],
                        indent=2,
                        default=str,
                    )
                )
            else:
                typer.echo(
                    f"Class mode: characterized {len(results)} method(s) on {class_name}."
                )
                for res in results:
                    line = (
                        f"  - {class_name}.{res.profile.name}: "
                        f"{len(res.input_cases)} cases"
                    )
                    if res.output_path:
                        line += f" -> {res.output_path}"
                    typer.echo(line)
        elif function:
            result = engine.characterize(
                file_path=str(file),
                function_name=function,
                max_cases=max_cases,
                coverage_threshold=coverage_threshold,
                max_rounds=max_rounds,
                allow_impure=allow_impure,
                output_path=str(out) if out else None,
            )
            _emit_result(result, json_out=json_out, out=out)
        else:
            # Module mode: characterize every pure top-level function.
            from . import analyzer

            try:
                names = analyzer.list_top_level_functions(str(file))
            except AttributeError:
                import ast as _ast

                src = Path(file).read_text()
                tree = _ast.parse(src)
                names = [
                    n.name
                    for n in tree.body
                    if isinstance(n, _ast.FunctionDef | _ast.AsyncFunctionDef)
                    and not n.name.startswith("_")
                ]

            results = []
            for fname in names:
                try:
                    res = engine.characterize(
                        file_path=str(file),
                        function_name=fname,
                        max_cases=max_cases,
                        coverage_threshold=coverage_threshold,
                        max_rounds=max_rounds,
                        allow_impure=allow_impure,
                        output_path=(
                            str(out / f"test_{fname}_pinned.py") if out else None
                        ),
                    )
                    results.append(res)
                except PinionError as exc:
                    typer.echo(
                        f"[skip] {fname}: {type(exc).__name__}: {exc}",
                        err=True,
                    )

            if json_out:
                typer.echo(
                    json.dumps(
                        [r.model_dump(mode="json") for r in results],
                        indent=2,
                        default=str,
                    )
                )
            else:
                typer.echo(
                    f"Module mode: characterized {len(results)} function(s)."
                )
                for res in results:
                    line = (
                        f"  - {res.profile.name}: "
                        f"{len(res.input_cases)} cases, "
                        f"coverage line={_ratio(res.coverage.lines_covered, res.coverage.lines_total):.0%} "
                        f"branch={_ratio(res.coverage.branches_covered, res.coverage.branches_total):.0%}"
                    )
                    if res.output_path:
                        line += f" -> {res.output_path}"
                    typer.echo(line)

    except AnalyzerError as exc:
        _die(exc, exit_code=3)
    except SynthesisError as exc:
        _die(exc, exit_code=4)
    except SandboxError as exc:
        _die(exc, exit_code=5)
    except CoverageError as exc:
        _die(exc, exit_code=6)
    except EmitterError as exc:
        _die(exc, exit_code=6)
    except LLMConfigError as exc:
        _die(exc, exit_code=7)
    except PinionError as exc:
        _die(exc, exit_code=1)


# ---------------------------------------------------------------------------
# `pinion-mcp serve` entry
# ---------------------------------------------------------------------------


def mcp_serve_entry() -> None:
    """Entry point bound to the ``pinion-mcp`` console script.

    We expose a tiny argparse-style surface (``--version``, ``--help``,
    ``--quiet``) and forward to ``pinion.mcp_server.serve()``.
    """
    import argparse

    parser = argparse.ArgumentParser(prog="pinion-mcp")
    sub = parser.add_subparsers(dest="cmd")

    p_serve = sub.add_parser("serve", help="Start the FastMCP stdio server.")
    p_serve.add_argument("--quiet", action="store_true")

    parser.add_argument("--version", action="store_true")

    args = parser.parse_args()

    if args.version:
        print(f"pinion-mcp {__version__}")  # noqa: T201
        return

    if args.cmd is None:
        # Default action: start the server (back-compat / DX nicety).
        from .mcp_server import serve

        serve()
        return

    if args.cmd == "serve":
        _configure_logging(quiet=getattr(args, "quiet", False))
        from .mcp_server import serve

        serve()
        return

    parser.print_help()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _configure_logging(quiet: bool) -> None:
    """Wire up stderr logging at INFO (or WARNING when --quiet)."""
    level_name = os.environ.get("PINION_LOG_LEVEL", "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)
    if quiet:
        level = max(level, logging.WARNING)
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )


def _emit_result(result, json_out: bool, out: Path | None) -> None:
    """Write the result to stdout (and optionally a file)."""
    if json_out:
        typer.echo(
            json.dumps(result.model_dump(mode="json"), indent=2, default=str)
        )
    else:
        if out is None:
            # No output file: print pytest code to stdout, summary to stderr.
            sys.stdout.write(result.pytest_code)
            if not result.pytest_code.endswith("\n"):
                sys.stdout.write("\n")
        # Always print a brief human-readable summary on stderr.
        cov = result.coverage
        line_pct = _ratio(cov.lines_covered, cov.lines_total)
        branch_pct = _ratio(cov.branches_covered, cov.branches_total)
        summary = (
            f"[pinion] {result.profile.name}: "
            f"{len(result.input_cases)} cases, "
            f"line {line_pct:.0%}, branch {branch_pct:.0%}, "
            f"rounds {result.llm_rounds}"
        )
        if result.output_path:
            summary += f" -> {result.output_path}"
        typer.echo(summary, err=True)


def _ratio(num: int, den: int) -> float:
    return (num / den) if den else 0.0


def _die(exc: PinionError, exit_code: int) -> None:
    """Print an error to stderr and exit with the given code."""
    typer.echo(
        f"[pinion] error ({type(exc).__name__}): {exc}\n  hint: {exc.hint}",
        err=True,
    )
    raise typer.Exit(code=exit_code)


__all__ = ["app", "mcp_serve_entry"]
