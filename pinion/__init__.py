"""Pinion — AI-Powered Characterization Test Generator MCP.

Public API re-exports for convenient access from downstream code:

    from pinion import FunctionProfile, InputCase, BehaviorCapture, CharacterizationResult

The full surface (engine, providers, MCP server) is reachable via the
explicit submodule paths, e.g. ``pinion.engine.characterize``.
"""

from __future__ import annotations

__version__ = "0.1.0"

from .models import (
    BehaviorCapture,
    CharacterizationResult,
    FunctionProfile,
    InputCase,
)

__all__ = [
    "__version__",
    "FunctionProfile",
    "InputCase",
    "BehaviorCapture",
    "CharacterizationResult",
]
