"""Pinion source code extracted as a standalone file for dogfooding.

This is the EXACT logic of ``pinion/providers.py::resolve_litellm_model``
with the only modification being inlined dependencies (the relative
imports are flattened so the module loads outside the ``pinion`` package).

Discovered limitation: Pinion v2 cannot characterize a function that lives
inside a package and uses relative imports without first installing /
adding the package to sys.path. coverage.py loads the file via
``importlib.util.spec_from_file_location`` which strips the package
context. This is captured in V2_ROADMAP as an open issue and a target for
v2.4 cache-time package-aware loading.

The behaviour pinned below is therefore the *real* Pinion routing logic,
not a toy example.
"""

from __future__ import annotations

from typing import Any, Literal


# ---------------------------------------------------------------------------
# Inlined dependencies (production code uses pydantic models / SecretStr /
# domain exceptions; we strip those to plain types for the standalone load)
# ---------------------------------------------------------------------------


class LLMConfigError(Exception):
    """Inlined version of pinion.exceptions.LLMConfigError."""

    def __init__(self, msg: str, hint: str | None = None) -> None:
        super().__init__(msg)
        self.hint = hint


class _SecretStrLike:
    """Tiny stand-in for pydantic SecretStr: only ``get_secret_value`` used."""

    def __init__(self, value: str) -> None:
        self._value = value

    def get_secret_value(self) -> str:
        return self._value


class LLMProviderConfig:
    """Inlined plain-class version of pinion.models.LLMProviderConfig.

    Production uses Pydantic V2; we keep field semantics identical.
    """

    def __init__(
        self,
        provider: Literal[
            "anthropic", "openai", "gemini", "ollama", "enterprise-gateway"
        ] = "anthropic",
        model: str = "claude-sonnet-4-5",
        api_base: str | None = None,
        api_key: _SecretStrLike | None = None,
        max_retries: int = 2,
        temperature: float = 0.2,
    ) -> None:
        self.provider = provider
        self.model = model
        self.api_base = api_base
        self.api_key = api_key
        self.max_retries = max_retries
        self.temperature = temperature


# ---------------------------------------------------------------------------
# Function under characterization — VERBATIM from pinion/providers.py
# ---------------------------------------------------------------------------


def resolve_litellm_model(config: LLMProviderConfig) -> tuple[str, dict]:
    """Convert an LLMProviderConfig to the call args LiteLLM wants.

    Returns ``(model_string, extra_kwargs)`` where ``model_string`` is the
    provider-prefixed identifier and ``extra_kwargs`` is the keyword-arg
    dict to splat into ``litellm.completion(**extra_kwargs)``.

    Raises ``LLMConfigError`` for missing keys or unknown providers.
    """

    provider = config.provider
    model = config.model

    if provider == "anthropic":
        if config.api_key is None:
            raise LLMConfigError(
                "Missing ANTHROPIC_API_KEY for provider=anthropic.",
                hint="Set ANTHROPIC_API_KEY or change PINION_LLM_PROVIDER.",
            )
        return (
            f"anthropic/{model}",
            {"api_key": config.api_key.get_secret_value()},
        )

    if provider == "openai":
        if config.api_key is None:
            raise LLMConfigError(
                "Missing OPENAI_API_KEY for provider=openai.",
                hint="Set OPENAI_API_KEY or change PINION_LLM_PROVIDER.",
            )
        return (
            f"openai/{model}",
            {"api_key": config.api_key.get_secret_value()},
        )

    if provider == "gemini":
        if config.api_key is None:
            raise LLMConfigError(
                "Missing GEMINI_API_KEY for provider=gemini.",
                hint=(
                    "Set GEMINI_API_KEY (or GOOGLE_API_KEY) or change "
                    "PINION_LLM_PROVIDER."
                ),
            )
        return (
            f"gemini/{model}",
            {"api_key": config.api_key.get_secret_value()},
        )

    if provider == "ollama":
        api_base = config.api_base or "http://localhost:11434"
        return (
            f"ollama/{model}",
            {"api_base": api_base},
        )

    if provider == "enterprise-gateway":
        if not config.api_base:
            raise LLMConfigError(
                "PINION_GATEWAY_URL is required for provider=enterprise-gateway.",
                hint="Set PINION_GATEWAY_URL to your internal gateway base URL.",
            )
        if config.api_key is None:
            raise LLMConfigError(
                "PINION_GATEWAY_API_KEY is required for provider=enterprise-gateway.",
                hint="Set PINION_GATEWAY_API_KEY to your gateway access token.",
            )
        if not model:
            raise LLMConfigError(
                "PINION_LLM_MODEL is required for provider=enterprise-gateway.",
                hint="Set PINION_LLM_MODEL to the gateway-side model name.",
            )
        return (
            f"openai/{model}",
            {
                "api_base": config.api_base,
                "api_key": config.api_key.get_secret_value(),
                "custom_llm_provider": "openai",
            },
        )

    raise LLMConfigError(
        f"Unknown provider {provider!r}.",
        hint=(
            "Valid providers: anthropic, openai, gemini, ollama, "
            "enterprise-gateway."
        ),
    )
