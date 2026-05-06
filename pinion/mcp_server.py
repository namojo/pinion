"""FastMCP stdio server exposing 3 tools.

See ``docs/SPEC.md`` §5 for the canonical tool surface.

This module is intentionally thin: it just adapts MCP tool calls into
:func:`pinion.engine.characterize` invocations and formats the result.

Domain exceptions (``PinionError`` subclasses) are converted into structured
error dicts containing ``error_class``, ``error_code``, ``message``, and
``hint``. The MCP framework will marshal whatever we return; raising an
exception is also acceptable (FastMCP turns it into a JSON-RPC error frame),
but for tools that may legitimately surface a user-facing failure, an
``ok=false`` payload reads more cleanly in agent transcripts.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from .exceptions import PinionError
from .models import CharacterizationResult

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# FastMCP server setup
# ---------------------------------------------------------------------------


def _build_server() -> Any:
    """Create the FastMCP instance and register the 3 tools.

    Pulled out so tests can introspect the server without booting stdio.
    Imports of ``mcp`` happen lazily so a non-MCP user (`pinion characterize`)
    doesn't pay the import cost.
    """
    from mcp.server.fastmcp import FastMCP

    server = FastMCP("pinion")

    @server.tool()
    def characterize_function(  # noqa: D401 — see SPEC §5.1 description
        file_path: str,
        function_name: str,
        max_cases: int = 10,
        coverage_threshold: float = 0.8,
        max_rounds: int = 3,
        output_path: str | None = None,
        allow_impure: bool = False,
    ) -> dict:
        """Generate characterization (regression) pytest tests for a single
        Python pure function. Returns a CharacterizationResult including the
        emitted pytest code."""
        from . import engine

        try:
            result = engine.characterize(
                file_path=file_path,
                function_name=function_name,
                max_cases=max_cases,
                coverage_threshold=coverage_threshold,
                max_rounds=max_rounds,
                allow_impure=allow_impure,
                output_path=output_path,
            )
            return _result_to_dict(result)
        except PinionError as exc:
            return _error_to_dict(exc)

    @server.tool()
    def characterize_method(
        file_path: str,
        class_name: str,
        method_name: str,
        max_cases: int = 10,
        coverage_threshold: float = 0.8,
        max_rounds: int = 3,
        output_path: str | None = None,
        allow_impure: bool = False,
        allow_stateful: bool = False,
    ) -> dict:
        """v2: Generate characterization tests for a single Python class
        method. Returns a CharacterizationResult including the emitted
        pytest code with @pytest.fixture-based instance setup."""
        from . import engine

        try:
            result = engine.characterize_method(
                file_path=file_path,
                class_name=class_name,
                method_name=method_name,
                max_cases=max_cases,
                coverage_threshold=coverage_threshold,
                max_rounds=max_rounds,
                allow_impure=allow_impure,
                allow_stateful=allow_stateful,
                output_path=output_path,
            )
            return _result_to_dict(result)
        except PinionError as exc:
            return _error_to_dict(exc)

    @server.tool()
    def characterize_module(
        file_path: str,
        max_cases_per_function: int = 5,
        coverage_threshold: float = 0.8,
        max_rounds: int = 3,
        output_dir: str | None = None,
        allow_impure: bool = False,
        name_pattern: str | None = None,
    ) -> dict:
        """Generate characterization tests for every pure top-level function
        in a module. Returns a list of CharacterizationResult, one per
        function (or per-function error dict). Failures don't abort the
        whole call."""
        from . import analyzer, engine

        results: list[dict] = []
        try:
            functions = analyzer.list_top_level_functions(file_path)
        except AttributeError:
            # Older analyzer without list_top_level_functions — degrade
            # gracefully via ast directly.
            functions = _list_top_level_functions_fallback(file_path)
        except PinionError as exc:
            return _error_to_dict(exc)

        for fname in functions:
            if name_pattern and name_pattern not in fname:
                continue
            try:
                output_path = None
                if output_dir:
                    output_path = str(
                        Path(output_dir) / f"test_{fname}_pinned.py"
                    )
                result = engine.characterize(
                    file_path=file_path,
                    function_name=fname,
                    max_cases=max_cases_per_function,
                    coverage_threshold=coverage_threshold,
                    max_rounds=max_rounds,
                    allow_impure=allow_impure,
                    output_path=output_path,
                )
                results.append(_result_to_dict(result))
            except PinionError as exc:
                results.append({
                    "function": fname,
                    **_error_to_dict(exc),
                })

        return {"ok": True, "results": results, "count": len(results)}

    @server.tool()
    def health_check(probe: bool = False) -> dict:
        """Check Pinion configuration and LLM provider reachability.

        When ``probe`` is False (default), only inspects environment variables
        and config — no network call. When True, sends a minimal LLM ping.
        """
        from . import __version__
        from .llm_client import LLMClient

        try:
            client = LLMClient.from_env()
        except PinionError as exc:
            return {
                "ok": False,
                "version": __version__,
                **_error_to_dict(exc),
            }

        info = client.health_check()
        info["version"] = __version__

        if not probe:
            return info

        # Probe path: send a minimal completion. Any error becomes ok=False.
        try:
            reply = client.complete(
                messages=[
                    {"role": "user", "content": "ping"},
                ],
                max_tokens=4,
            )
            info["probe"] = {"ok": True, "reply_excerpt": reply[:64]}
        except PinionError as exc:
            info["ok"] = False
            info["probe"] = {
                "ok": False,
                **_error_to_dict(exc),
            }
        except Exception as exc:  # noqa: BLE001
            info["ok"] = False
            info["probe"] = {
                "ok": False,
                "error_class": type(exc).__name__,
                "message": str(exc),
            }

        return info

    return server


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _result_to_dict(result: CharacterizationResult) -> dict:
    """Pydantic model -> JSON-serializable dict (with ok=True envelope)."""
    return {
        "ok": True,
        **result.model_dump(),
    }


def _error_to_dict(exc: PinionError) -> dict:
    """PinionError -> structured error dict. Stable shape for clients."""
    return {
        "ok": False,
        "error_class": type(exc).__name__,
        "error_code": getattr(exc, "error_code", 1),
        "message": str(exc),
        "hint": getattr(exc, "hint", ""),
    }


def _list_top_level_functions_fallback(file_path: str) -> list[str]:
    """Fallback for module-mode when analyzer doesn't expose a helper."""
    import ast

    src = Path(file_path).read_text()
    tree = ast.parse(src)
    names: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            if not node.name.startswith("_"):
                names.append(node.name)
    return names


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------


# Lazy module-level singleton: built on first use. We avoid building at
# import time because the FastMCP constructor wires logging that some test
# environments don't tolerate.
_server_singleton: Any | None = None


def get_server() -> Any:
    """Return (and lazily build) the FastMCP server instance."""
    global _server_singleton
    if _server_singleton is None:
        _server_singleton = _build_server()
    return _server_singleton


def serve() -> None:
    """Run the FastMCP server over stdio (blocking)."""
    server = get_server()
    server.run(transport="stdio")


# Alias to match SPEC §3.9 naming.
serve_stdio = serve


__all__ = [
    "get_server",
    "serve",
    "serve_stdio",
]
