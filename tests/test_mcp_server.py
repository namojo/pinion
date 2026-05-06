"""Unit tests for :mod:`pinion.mcp_server` — tool registration and shape."""

from __future__ import annotations

import pytest

from pinion import mcp_server


def test_get_server_returns_singleton() -> None:
    s1 = mcp_server.get_server()
    s2 = mcp_server.get_server()
    assert s1 is s2


def test_three_tools_registered() -> None:
    server = mcp_server.get_server()
    # FastMCP keeps tools in a registry. Different versions of mcp expose
    # different attributes; we try the most stable ones first.
    names = _list_tool_names(server)
    assert "characterize_function" in names
    assert "characterize_module" in names
    assert "health_check" in names
    assert len([n for n in names if n in {
        "characterize_function", "characterize_module", "health_check"
    }]) == 3


def test_serve_aliases_exist() -> None:
    assert hasattr(mcp_server, "serve")
    assert hasattr(mcp_server, "serve_stdio")
    assert mcp_server.serve_stdio is mcp_server.serve


def test_error_to_dict_shape() -> None:
    from pinion.exceptions import AnalyzerError

    out = mcp_server._error_to_dict(  # type: ignore[attr-defined]
        AnalyzerError("missing function", hint="check name"),
    )
    assert out["ok"] is False
    assert out["error_class"] == "AnalyzerError"
    assert out["error_code"] == 3
    assert out["message"] == "missing function"
    assert out["hint"] == "check name"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _list_tool_names(server) -> list[str]:
    """Best-effort introspection across FastMCP versions."""
    # Newer FastMCP exposes ``list_tools`` as a coroutine on the server;
    # internal _tool_manager has a sync ``list_tools`` method.
    if hasattr(server, "_tool_manager"):
        tools = server._tool_manager.list_tools()
        return [getattr(t, "name", None) or t["name"] for t in tools]
    if hasattr(server, "tools"):
        return list(server.tools.keys())
    if hasattr(server, "_tools"):
        return list(server._tools.keys())
    raise pytest.skip.Exception("Unknown FastMCP shape; cannot introspect tools.")
