"""High-level LLM client wrapping LiteLLM.

This module exposes :class:`LLMClient`, a thin wrapper around
``litellm.completion(...)`` that:

* accepts an :class:`~pinion.models.LLMProviderConfig` (or builds one from
  environment variables via :meth:`LLMClient.from_env`),
* resolves the provider/model via :func:`pinion.providers.resolve_litellm_model`,
* exposes :meth:`complete` for chat-style requests with optional JSON mode,
* exposes :meth:`health_check` that does **not** make network calls (the
  default Pinion stance — explicit ``probe=True`` lives at the MCP/CLI layer).

The synthesizer module (``pinion.synthesizer``) consumes this class via
duck-typed protocol matching: anything that has a ``complete(messages, **kw)
-> str`` method works. See ``LLMClientProtocol`` below for the explicit
contract that core-builder code can import.
"""

from __future__ import annotations

import logging
from typing import Any, Protocol, runtime_checkable

from .exceptions import LLMConfigError, SynthesisError
from .models import LLMProviderConfig
from .providers import build_config_from_env, resolve_litellm_model

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Protocol for duck-typed consumers (synthesizer)
# ---------------------------------------------------------------------------


@runtime_checkable
class LLMClientProtocol(Protocol):
    """Minimal contract every Pinion LLM client must satisfy.

    The synthesizer accepts any object matching this protocol so tests can
    inject in-memory fakes without spinning up a real client.
    """

    def complete(
        self, messages: list[dict[str, Any]], **kwargs: Any
    ) -> str:  # pragma: no cover - protocol
        """Send a chat-style request and return the assistant's text."""
        ...

    def health_check(self) -> dict[str, Any]:  # pragma: no cover - protocol
        """Return a small dict describing client readiness."""
        ...


# ---------------------------------------------------------------------------
# Concrete client
# ---------------------------------------------------------------------------


class LLMClient:
    """Concrete LiteLLM-backed client.

    Constructed either with an explicit :class:`LLMProviderConfig` or via
    :meth:`from_env` for the default env-driven setup.

    The class is intentionally thin — the heavy lifting (provider routing,
    retry, parameter shaping) lives in LiteLLM, and provider validation lives
    in :mod:`pinion.providers`.
    """

    def __init__(self, config: LLMProviderConfig | None = None) -> None:
        self.config: LLMProviderConfig = config or build_config_from_env()

    # -- factories -----------------------------------------------------------

    @classmethod
    def from_env(cls) -> "LLMClient":
        """Build a client by reading environment variables.

        Equivalent to ``LLMClient(build_config_from_env())``.
        """
        return cls(build_config_from_env())

    # -- main API ------------------------------------------------------------

    def complete(
        self,
        messages: list[dict[str, Any]],
        *,
        response_format: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        **extra: Any,
    ) -> str:
        """Send a chat-style request and return the assistant's text.

        Args:
            messages: OpenAI-format chat messages: ``[{"role": ..., "content": ...}, ...]``.
            response_format: Pass ``"json"`` (or ``"json_object"``) to opt
                into JSON-mode where the provider supports it. We translate
                this to LiteLLM's ``response_format={"type": "json_object"}``.
            temperature: Override config temperature.
            max_tokens: Optional output cap.
            **extra: Forwarded verbatim to ``litellm.completion``.

        Returns:
            The first choice's message content as a string.

        Raises:
            LLMConfigError: provider config is invalid (missing key/URL).
            SynthesisError: LiteLLM raised any error during the call.
        """
        # Late import keeps litellm out of cold-start unless the LLM is used.
        # litellm pulls in many transitive deps; importing it lazily speeds
        # up `pinion --help` and unit tests that mock the LLM entirely.
        try:
            import litellm  # type: ignore[import-not-found]
        except ImportError as exc:  # pragma: no cover - install issue
            raise LLMConfigError(
                "litellm is not installed. Run `pip install litellm`.",
                hint="Install pinion-mcp[dev] or add litellm to your env.",
            ) from exc

        model_string, provider_kwargs = resolve_litellm_model(self.config)

        call_kwargs: dict[str, Any] = {
            "model": model_string,
            "messages": messages,
            "temperature": (
                temperature if temperature is not None else self.config.temperature
            ),
            "num_retries": self.config.max_retries,
            **provider_kwargs,
        }

        if max_tokens is not None:
            call_kwargs["max_tokens"] = max_tokens

        if response_format in {"json", "json_object"}:
            # OpenAI-style JSON mode. Anthropic ignores it in current LiteLLM
            # versions but the prompt template also enforces JSON, so dual
            # belt-and-suspenders is fine.
            call_kwargs["response_format"] = {"type": "json_object"}

        # Caller-supplied extras win (last wins semantics in dict expansion).
        call_kwargs.update(extra)

        logger.debug(
            "LLMClient.complete provider=%s model=%s api_base=%s",
            self.config.provider,
            model_string,
            self.config.api_base,
        )

        try:
            response = litellm.completion(**call_kwargs)
        except Exception as exc:  # noqa: BLE001 — LiteLLM errors are heterogeneous
            raise SynthesisError(
                f"LLM call failed: {type(exc).__name__}: {exc}",
                hint=(
                    "Check provider credentials and connectivity. "
                    "Run `pinion-mcp` and call health_check(probe=true)."
                ),
            ) from exc

        # LiteLLM mirrors OpenAI's response shape.
        try:
            content = response["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise SynthesisError(
                f"LLM response was not in the expected shape: {response!r}",
                hint="The provider returned a non-OpenAI-compatible payload.",
            ) from exc

        if not isinstance(content, str):
            content = str(content) if content is not None else ""

        return content

    # -- diagnostics ---------------------------------------------------------

    def health_check(self) -> dict[str, Any]:
        """Report config status without making any network calls.

        Returns a dict containing:

        * ``ok``         -- True iff the config looks complete enough to call.
        * ``provider``   -- selected provider name.
        * ``model``      -- resolved model identifier.
        * ``api_base``   -- effective API base URL or None.
        * ``missing``    -- list of required env vars / config fields not set.

        Network probing (i.e. an actual round-trip ping) is the caller's job
        — see ``mcp_server.health_check(probe=True)``.
        """

        provider = self.config.provider
        missing: list[str] = []

        if provider == "anthropic" and self.config.api_key is None:
            missing.append("ANTHROPIC_API_KEY")
        elif provider == "openai" and self.config.api_key is None:
            missing.append("OPENAI_API_KEY")
        elif provider == "gemini" and self.config.api_key is None:
            missing.append("GEMINI_API_KEY")
        elif provider == "enterprise-gateway":
            if not self.config.api_base:
                missing.append("PINION_GATEWAY_URL")
            if self.config.api_key is None:
                missing.append("PINION_GATEWAY_API_KEY")
            if not self.config.model:
                missing.append("PINION_LLM_MODEL")
        # ollama: no required env vars beyond the (defaulted) URL.

        return {
            "ok": not missing,
            "provider": provider,
            "model": self.config.model,
            "api_base": self.config.api_base,
            "missing": missing,
        }


__all__ = [
    "LLMClient",
    "LLMClientProtocol",
]
