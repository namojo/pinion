"""Domain exceptions for Pinion.

All Pinion errors inherit from :class:`PinionError`. Each carries a numeric
``error_code`` used to map to CLI exit codes and MCP JSON-RPC error codes
(see ``docs/SPEC.md`` §9 for the full table).

Layout:

    PinionError                 (1)  — generic / unmapped
    ├── AnalyzerError           (3)  — file not found, parse error, impure refusal
    ├── SynthesisError          (4)  — LLM output invalid or zero valid cases
    ├── SandboxError            (5)  — generic sandbox failure
    │   ├── SandboxTimeout      (51) — per-case wall-clock or RLIMIT_CPU
    │   ├── SandboxResourceLimit(52) — RLIMIT_AS / RLIMIT_NOFILE hit
    │   └── SandboxCrash        (53) — driver process died unexpectedly
    ├── CoverageError           (6)  — coverage.py failure
    ├── LLMConfigError          (7)  — missing API key, unknown provider
    └── EmitterError            (8)  — generated pytest fails self-check

Each exception accepts ``message`` and an optional ``hint``. The ``hint`` is a
short, user-facing remediation tip surfaced by the CLI and MCP error frames.
"""

from __future__ import annotations


class PinionError(Exception):
    """Base class for every domain-level error raised by Pinion."""

    error_code: int = 1
    """Numeric code used for CLI exit and MCP JSON-RPC error mapping."""

    default_hint: str = (
        "Internal Pinion error. Re-run with PINION_LOG_LEVEL=DEBUG for more detail."
    )
    """Human-readable remediation tip shown when no ``hint`` is provided."""

    def __init__(self, message: str = "", hint: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint or self.default_hint

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.message or self.__class__.__name__


class AnalyzerError(PinionError):
    """Raised by :mod:`pinion.analyzer` when profiling fails or the function is unsafe."""

    error_code = 3
    default_hint = (
        "Check the file path and function name. "
        "Pass --allow-impure to opt in to impure functions."
    )


class SynthesisError(PinionError):
    """Raised by :mod:`pinion.synthesizer` when the LLM returned no usable cases."""

    error_code = 4
    default_hint = (
        "Check PINION_LLM_PROVIDER and the corresponding API key. "
        "Use `pinion-mcp` and call health_check(probe=true) to verify connectivity."
    )


class SandboxError(PinionError):
    """Generic sandbox failure that does not fit a more specific subclass."""

    error_code = 5
    default_hint = (
        "Inspect BehaviorCapture.stderr. "
        "Adjust PINION_SANDBOX_TIMEOUT and PINION_SANDBOX_MEMORY_MB if needed."
    )


class SandboxTimeout(SandboxError):
    """A sandboxed case exceeded its wall-clock or CPU budget."""

    error_code = 51
    default_hint = (
        "Increase PINION_SANDBOX_TIMEOUT, or constrain inputs to smaller sizes."
    )


class SandboxResourceLimit(SandboxError):
    """A sandboxed case hit RLIMIT_AS or RLIMIT_NOFILE."""

    error_code = 52
    default_hint = "Increase PINION_SANDBOX_MEMORY_MB."


class SandboxCrash(SandboxError):
    """The sandbox driver process died unexpectedly (e.g. fatal import, segfault)."""

    error_code = 53
    default_hint = "Inspect BehaviorCapture.stderr for a traceback."


class CoverageError(PinionError):
    """Raised when ``coverage.py`` cannot be started or fails to measure."""

    error_code = 6
    default_hint = (
        "Ensure no other coverage instance is active in the same process. "
        "If running under pytest, disable pytest-cov for this run."
    )


class LLMConfigError(PinionError):
    """Raised when the LLM provider configuration is invalid or incomplete."""

    error_code = 7
    default_hint = (
        "Set the API key for your provider, "
        "or change PINION_LLM_PROVIDER to one that is configured."
    )


class EmitterError(PinionError):
    """Raised when emitter post-checks (syntax / import) fail."""

    error_code = 8
    default_hint = (
        "Open an issue with the failing FunctionProfile and capture so we can fix the template."
    )


__all__ = [
    "AnalyzerError",
    "CoverageError",
    "EmitterError",
    "LLMConfigError",
    "PinionError",
    "SandboxCrash",
    "SandboxError",
    "SandboxResourceLimit",
    "SandboxTimeout",
    "SynthesisError",
]
