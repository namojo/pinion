"""LLM provider abstraction — env-to-LiteLLM mapping.

This module owns the mapping from :class:`~pinion.models.LLMProviderConfig` to
the call signature LiteLLM expects (``model`` string + ``extra_kwargs`` dict).
It also reads environment variables to construct a default config.

See ``docs/SPEC.md`` §7 for the canonical provider table and §8 for the
environment-variable list.

The five supported providers (v1):

* ``anthropic``           — direct Anthropic API (default). Uses ANTHROPIC_API_KEY.
* ``openai``              — direct OpenAI API (ChatGPT). Uses OPENAI_API_KEY.
* ``gemini``              — Google AI Studio (Gemini). Uses GEMINI_API_KEY.
* ``ollama``              — local Ollama server, OpenAI-compatible.
* ``enterprise-gateway``  — internal OpenAI-compatible LLM gateway. Wired
                            but inactive by default; activated purely by
                            environment variables (no code change).

The ``enterprise-gateway`` branch assumes an OpenAI-compatible HTTP
endpoint (``POST /v1/chat/completions`` with ``Authorization: Bearer``).
This is the most common gateway pattern.
"""

from __future__ import annotations

import os

from pydantic import SecretStr

from .exceptions import LLMConfigError
from .models import LLMProviderConfig

# ---------------------------------------------------------------------------
# Provider defaults (model name when PINION_LLM_MODEL is not set)
# ---------------------------------------------------------------------------

_PROVIDER_DEFAULT_MODEL: dict[str, str] = {
    "anthropic": "claude-sonnet-4-5",
    "openai": "gpt-4o-mini",
    "gemini": "gemini-2.5-flash",
    "ollama": "qwen2.5-coder",
    # enterprise-gateway has no default — user must set PINION_LLM_MODEL.
    "enterprise-gateway": "",
}

_VALID_PROVIDERS = frozenset(_PROVIDER_DEFAULT_MODEL.keys())


# ---------------------------------------------------------------------------
# Env -> Config
# ---------------------------------------------------------------------------


def build_config_from_env() -> LLMProviderConfig:
    """Build an :class:`LLMProviderConfig` purely from environment variables.

    Reads (see SPEC §8):

    * ``PINION_LLM_PROVIDER``    — provider selector. Default ``anthropic``.
    * ``PINION_LLM_MODEL``       — model identifier. Per-provider default.
    * ``PINION_LLM_TEMPERATURE`` — sampling temperature. Default ``0.2``.
    * ``PINION_LLM_MAX_RETRIES`` — LiteLLM retries. Default ``2``.
    * Provider-specific:

        - ``anthropic``           -> ``ANTHROPIC_API_KEY``
        - ``openai``              -> ``OPENAI_API_KEY``
        - ``gemini``              -> ``GEMINI_API_KEY``
        - ``ollama``              -> ``PINION_OLLAMA_URL`` (api_base)
        - ``enterprise-gateway``  -> ``PINION_GATEWAY_URL``,
                                     ``PINION_GATEWAY_API_KEY``

    Raises:
        LLMConfigError: when the provider name is invalid, or when the
            selected provider is missing required environment variables.
    """

    provider = os.environ.get("PINION_LLM_PROVIDER", "anthropic").strip()
    if provider not in _VALID_PROVIDERS:
        raise LLMConfigError(
            f"Unknown PINION_LLM_PROVIDER={provider!r}. "
            f"Valid: {sorted(_VALID_PROVIDERS)}.",
            hint="Set PINION_LLM_PROVIDER to one of the supported providers.",
        )

    model = (
        os.environ.get("PINION_LLM_MODEL", "").strip()
        or _PROVIDER_DEFAULT_MODEL[provider]
    )

    api_base: str | None = None
    api_key: SecretStr | None = None

    if provider == "anthropic":
        raw = os.environ.get("ANTHROPIC_API_KEY")
        api_key = SecretStr(raw) if raw else None
    elif provider == "openai":
        raw = os.environ.get("OPENAI_API_KEY")
        api_key = SecretStr(raw) if raw else None
    elif provider == "gemini":
        # Google AI Studio API key — distinct from Vertex AI service-account auth.
        # LiteLLM accepts either GEMINI_API_KEY or GOOGLE_API_KEY; we honor both
        # so users with existing Google tooling don't have to re-set their env.
        raw = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        api_key = SecretStr(raw) if raw else None
    elif provider == "ollama":
        api_base = os.environ.get("PINION_OLLAMA_URL", "http://localhost:11434")
        # Ollama doesn't require an API key, but LiteLLM's openai-compatible
        # branch sometimes wants something non-empty. Leave None; consumers
        # may default to a placeholder.
    elif provider == "enterprise-gateway":
        api_base = os.environ.get("PINION_GATEWAY_URL")
        raw = os.environ.get("PINION_GATEWAY_API_KEY")
        api_key = SecretStr(raw) if raw else None
        # We do NOT raise here yet — config object construction itself stays
        # cheap. The completion-time check (resolve_litellm_model below)
        # raises LLMConfigError if URL/key are still missing.

    try:
        temperature = float(os.environ.get("PINION_LLM_TEMPERATURE", "0.2"))
    except ValueError as exc:
        raise LLMConfigError(
            f"PINION_LLM_TEMPERATURE must be a float, got "
            f"{os.environ.get('PINION_LLM_TEMPERATURE')!r}.",
            hint="Set PINION_LLM_TEMPERATURE to a value in [0.0, 2.0].",
        ) from exc

    try:
        max_retries = int(os.environ.get("PINION_LLM_MAX_RETRIES", "2"))
    except ValueError as exc:
        raise LLMConfigError(
            f"PINION_LLM_MAX_RETRIES must be an integer, got "
            f"{os.environ.get('PINION_LLM_MAX_RETRIES')!r}.",
            hint="Set PINION_LLM_MAX_RETRIES to a non-negative integer.",
        ) from exc

    return LLMProviderConfig(
        provider=provider,  # type: ignore[arg-type]
        model=model or _PROVIDER_DEFAULT_MODEL.get(provider, ""),
        api_base=api_base,
        api_key=api_key,
        max_retries=max_retries,
        temperature=temperature,
    )


# ---------------------------------------------------------------------------
# Config -> LiteLLM
# ---------------------------------------------------------------------------


def resolve_litellm_model(config: LLMProviderConfig) -> tuple[str, dict]:
    """Convert an :class:`LLMProviderConfig` to the call args LiteLLM wants.

    Returns:
        ``(model_string, extra_kwargs)`` where ``model_string`` is the
        provider-prefixed identifier (e.g. ``"anthropic/claude-sonnet-4-5"``,
        ``"openai/gpt-4o-mini"``) and ``extra_kwargs`` is a dict of additional
        keyword arguments to splat into ``litellm.completion(**extra_kwargs)``
        (e.g. ``api_base``, ``api_key``).

    Raises:
        LLMConfigError: missing API key (``anthropic``/``openai``), missing
            ``api_base`` or ``api_key`` (``enterprise-gateway``), or unknown
            provider.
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
                    "Set GEMINI_API_KEY (or GOOGLE_API_KEY) — get one free at "
                    "https://aistudio.google.com/apikey — or change PINION_LLM_PROVIDER."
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
        # Both URL and key required at completion time. We were lenient in
        # build_config_from_env so import-time failures don't trip non-users.
        if not config.api_base:
            raise LLMConfigError(
                "PINION_GATEWAY_URL is required for provider=enterprise-gateway.",
                hint=(
                    "Set PINION_GATEWAY_URL to your internal LLM gateway base URL, "
                    "e.g. https://internal-llm.example.com/v1."
                ),
            )
        if config.api_key is None:
            raise LLMConfigError(
                "PINION_GATEWAY_API_KEY is required for provider=enterprise-gateway.",
                hint="Set PINION_GATEWAY_API_KEY to your gateway access token.",
            )
        if not model:
            raise LLMConfigError(
                "PINION_LLM_MODEL is required for provider=enterprise-gateway.",
                hint=(
                    "Set PINION_LLM_MODEL to the gateway-side model name "
                    "(e.g. claude-sonnet-4-5)."
                ),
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
            "Valid providers: anthropic, openai, gemini, ollama, enterprise-gateway."
        ),
    )


__all__ = [
    "build_config_from_env",
    "resolve_litellm_model",
]
