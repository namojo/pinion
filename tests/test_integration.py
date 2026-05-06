"""End-to-end integration tests for Pinion.

These exercise the full pipeline (analyzer -> synthesizer -> sandbox ->
coverage_check -> emitter) using a hand-rolled fake LLM client. No real
network is touched.

Coverage focus:

* Full :func:`pinion.engine.characterize` cycle with mock LLM produces a
  populated :class:`CharacterizationResult`.
* Emitted pytest code actually executes and passes when run as a child
  process via ``python -m pytest`` against the synthesized test file.
* The ``enterprise-gateway`` provider branch is reachable purely via env
  vars; the LLM client's ``health_check`` reports the branch correctly
  without making network calls.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any

import pytest

from pinion import engine
from pinion.exceptions import LLMConfigError
from pinion.llm_client import LLMClient
from pinion.models import LLMProviderConfig


REPO_ROOT = Path(__file__).resolve().parent.parent
DEMO_FILE = REPO_ROOT / "examples" / "demo_legacy.py"


# ---------------------------------------------------------------------------
# Fake LLM client (used by the engine via dependency injection)
# ---------------------------------------------------------------------------


class _CannedLLM:
    """Returns predetermined JSON payloads on each .complete() call."""

    def __init__(self, payloads: list[dict[str, Any]]) -> None:
        self._payloads = list(payloads)
        self.calls: list[tuple[list[dict[str, str]], dict[str, Any]]] = []

    def complete(self, messages: list[dict[str, str]], **kwargs: Any) -> str:
        self.calls.append((messages, dict(kwargs)))
        if not self._payloads:
            # Once exhausted, return an empty cases list (engine sees zero
            # new cases and stops looping).
            return json.dumps({"cases": []})
        nxt = self._payloads.pop(0)
        return json.dumps(nxt)

    def health_check(self) -> dict[str, Any]:
        return {"ok": True, "provider": "canned-mock", "model": "fake-1"}


def _slugify_payload() -> dict[str, Any]:
    """Hand-curated cases for ``slugify``. Covers normal/boundary/exception."""
    return {
        "cases": [
            {
                "id": "normal_simple",
                "args": ["Hello World"],
                "kwargs": {},
                "rationale": "ordinary alphanumeric input with one space",
                "expected_category": "normal",
            },
            {
                "id": "normal_punctuation",
                "args": ["Hello, World!  Foo--Bar"],
                "kwargs": {},
                "rationale": "punctuation and double-hyphen collapse path",
                "expected_category": "normal",
            },
            {
                "id": "boundary_empty",
                "args": [""],
                "kwargs": {},
                "rationale": "empty string short-circuit branch",
                "expected_category": "boundary",
            },
            {
                "id": "boundary_whitespace_only",
                "args": ["   \t  "],
                "kwargs": {},
                "rationale": "whitespace-only triggers the empty-stripped branch",
                "expected_category": "boundary",
            },
            {
                "id": "exception_non_string",
                "args": [123],
                "kwargs": {},
                "rationale": "non-string triggers TypeError",
                "expected_category": "exception",
            },
        ]
    }


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_engine_full_cycle_produces_characterization_result(tmp_path: Path) -> None:
    """End-to-end: analyzer -> synth (mock) -> sandbox -> coverage -> emit."""
    out_path = tmp_path / "test_slugify_pinned.py"

    fake = _CannedLLM([_slugify_payload()])

    result = engine.characterize(
        file_path=str(DEMO_FILE),
        function_name="slugify",
        max_cases=8,
        coverage_threshold=0.6,
        max_rounds=1,
        output_path=str(out_path),
        llm_client=fake,
    )

    # Profile is populated.
    assert result.profile.name == "slugify"
    assert result.profile.is_pure_candidate is True
    assert result.profile.branch_count >= 1

    # Five mock cases -> five captures in the same order.
    assert len(result.input_cases) == 5
    assert len(result.captures) == 5
    assert [c.id for c in result.input_cases] == [
        capture.input_case_id for capture in result.captures
    ]

    # Every capture corresponds to either a successful return or a captured
    # exception (TypeError for the bad input). No sandbox-level violations.
    by_id = {c.input_case_id: c for c in result.captures}
    assert by_id["normal_simple"].return_value
    assert by_id["normal_simple"].exception_type is None
    assert by_id["exception_non_string"].exception_type == "builtins.TypeError"

    # No sandbox violations on any case.
    for cap in result.captures:
        assert cap.sandbox_violations == []

    # Pytest code was emitted and persisted.
    assert result.pytest_code.startswith("# Generated by Pinion")
    assert out_path.exists()
    written = out_path.read_text()
    assert "def test_slugify__normal_simple" in written
    assert "with pytest.raises(TypeError)" in written

    # Coverage was measured.
    assert result.coverage.lines_total >= 1
    # We only asked for 1 round; engine should report exactly that.
    assert result.llm_rounds == 1
    # LLM was called exactly once (fake recorded one call).
    assert len(fake.calls) == 1


def test_emitted_pytest_runs_and_passes(tmp_path: Path) -> None:
    """The generated pytest file must actually run cleanly under pytest."""
    out_path = tmp_path / "test_slugify_pinned.py"
    fake = _CannedLLM([_slugify_payload()])

    engine.characterize(
        file_path=str(DEMO_FILE),
        function_name="slugify",
        max_cases=8,
        coverage_threshold=0.6,
        max_rounds=1,
        output_path=str(out_path),
        llm_client=fake,
    )
    assert out_path.exists(), "engine did not write the pytest file"

    # Run the synthesized test file as a fresh subprocess so it doesn't
    # interfere with the parent pytest session.
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", str(out_path), "-v", "--no-header", "-p", "no:cacheprovider"],
        capture_output=True,
        text=True,
        cwd=str(tmp_path),
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, (
        f"generated pytest failed:\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    )
    assert "passed" in proc.stdout


def test_engine_refuses_impure_function_without_flag(tmp_path: Path) -> None:
    """Smoke test that the impurity gate fires before the LLM is called."""
    impure_src = textwrap.dedent('''
        import os
        def write_marker(path: str) -> None:
            os.makedirs(path, exist_ok=True)
    ''').lstrip()
    impure_file = tmp_path / "impure.py"
    impure_file.write_text(impure_src)

    fake = _CannedLLM([])
    from pinion.exceptions import AnalyzerError

    with pytest.raises(AnalyzerError):
        engine.characterize(
            file_path=str(impure_file),
            function_name="write_marker",
            max_cases=2,
            max_rounds=1,
            llm_client=fake,
        )

    # And the LLM was never invoked.
    assert fake.calls == []


# ---------------------------------------------------------------------------
# enterprise-gateway branch reachability (no network)
# ---------------------------------------------------------------------------


def test_enterprise_gateway_branch_reaches_health_check(monkeypatch: pytest.MonkeyPatch) -> None:
    """Setting PINION_LLM_PROVIDER=enterprise-gateway routes config + health
    check through the enterprise branch. We assert that:

    * ``build_config_from_env`` returns provider='enterprise-gateway'.
    * ``LLMClient.health_check()`` reports ok=True when URL+KEY+MODEL are set.
    * ``resolve_litellm_model`` produces the openai-compat model string with
      api_base/api_key wired in (the spec'd branch).
    * Missing env vars produce ok=False with the expected ``missing`` keys.
    """
    monkeypatch.setenv("PINION_LLM_PROVIDER", "enterprise-gateway")
    monkeypatch.setenv("PINION_LLM_MODEL", "claude-sonnet-4-5")
    monkeypatch.setenv("PINION_GATEWAY_URL", "https://internal-llm.example.com/v1")
    monkeypatch.setenv("PINION_GATEWAY_API_KEY", "test-token")
    # Make sure parent ANTHROPIC_API_KEY does not leak into config branch
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    from pinion import providers

    config = providers.build_config_from_env()
    assert config.provider == "enterprise-gateway"
    assert config.api_base == "https://internal-llm.example.com/v1"
    assert config.api_key is not None

    client = LLMClient(config=config)
    info = client.health_check()
    assert info["ok"] is True
    assert info["provider"] == "enterprise-gateway"
    assert info["api_base"] == "https://internal-llm.example.com/v1"
    assert info["missing"] == []

    # Resolver must produce the OpenAI-compat shape.
    model_string, kwargs = providers.resolve_litellm_model(config)
    assert model_string == "openai/claude-sonnet-4-5"
    assert kwargs["api_base"] == "https://internal-llm.example.com/v1"
    assert kwargs["api_key"] == "test-token"
    assert kwargs["custom_llm_provider"] == "openai"


def test_enterprise_gateway_missing_env_reports_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    """When URL/KEY are absent, health_check reports them in 'missing' and
    resolve_litellm_model raises LLMConfigError."""
    monkeypatch.setenv("PINION_LLM_PROVIDER", "enterprise-gateway")
    monkeypatch.delenv("PINION_GATEWAY_URL", raising=False)
    monkeypatch.delenv("PINION_GATEWAY_API_KEY", raising=False)
    monkeypatch.delenv("PINION_LLM_MODEL", raising=False)

    from pinion import providers

    config = providers.build_config_from_env()
    client = LLMClient(config=config)
    info = client.health_check()
    assert info["ok"] is False
    assert "PINION_GATEWAY_URL" in info["missing"]
    assert "PINION_GATEWAY_API_KEY" in info["missing"]

    with pytest.raises(LLMConfigError):
        providers.resolve_litellm_model(config)


def test_default_provider_is_anthropic(monkeypatch: pytest.MonkeyPatch) -> None:
    """Default config is anthropic — proves the gateway branch is opt-in only."""
    for k in ("PINION_LLM_PROVIDER", "PINION_LLM_MODEL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "stub")

    from pinion import providers

    config = providers.build_config_from_env()
    assert config.provider == "anthropic"
    assert config.model == "claude-sonnet-4-5"


# ---------------------------------------------------------------------------
# MCP server sanity
# ---------------------------------------------------------------------------


def test_mcp_server_registers_three_tools() -> None:
    """The MCP server boots and exposes the three SPEC §5 v1 tools.

    v2.0 adds ``characterize_method`` additively. The v1 tools must keep
    being registered; this test asserts they are present rather than
    asserting an exact set, which would break additive evolution.
    """
    from pinion import mcp_server

    server = mcp_server.get_server()
    # Use the tool manager (FastMCP internal) to enumerate.
    tools = server._tool_manager.list_tools()  # noqa: SLF001
    names = set(getattr(t, "name", None) or t["name"] for t in tools)
    assert {"characterize_function", "characterize_module", "health_check"} <= names
