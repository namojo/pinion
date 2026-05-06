"""Unit tests for :mod:`pinion.llm_client` and :mod:`pinion.providers`.

These tests verify provider-branch routing without making any network calls.
The ``litellm.completion`` symbol is monkey-patched to record the args.
"""

from __future__ import annotations

import pytest
from pydantic import SecretStr

from pinion import llm_client as _llm_client_mod
from pinion import providers
from pinion.exceptions import LLMConfigError, SynthesisError
from pinion.llm_client import LLMClient, LLMClientProtocol
from pinion.models import LLMProviderConfig


# ---------------------------------------------------------------------------
# build_config_from_env: env -> config
# ---------------------------------------------------------------------------


def test_build_config_from_env_anthropic_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PINION_LLM_PROVIDER", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    cfg = providers.build_config_from_env()
    assert cfg.provider == "anthropic"
    assert cfg.api_key is not None and cfg.api_key.get_secret_value() == "test-key"


def test_build_config_from_env_openai(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PINION_LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    cfg = providers.build_config_from_env()
    assert cfg.provider == "openai"
    assert cfg.model == "gpt-4o-mini"
    assert cfg.api_key is not None and cfg.api_key.get_secret_value() == "sk-test"


def test_build_config_from_env_gemini(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PINION_LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-test")
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    cfg = providers.build_config_from_env()
    assert cfg.provider == "gemini"
    assert cfg.model == "gemini-2.5-flash"
    assert cfg.api_key is not None and cfg.api_key.get_secret_value() == "AIza-test"


def test_build_config_from_env_gemini_accepts_google_api_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Users with existing Google tooling can keep using GOOGLE_API_KEY."""
    monkeypatch.setenv("PINION_LLM_PROVIDER", "gemini")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("GOOGLE_API_KEY", "google-test")
    cfg = providers.build_config_from_env()
    assert cfg.api_key is not None
    assert cfg.api_key.get_secret_value() == "google-test"


def test_build_config_from_env_enterprise_gateway(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PINION_LLM_PROVIDER", "enterprise-gateway")
    monkeypatch.setenv("PINION_LLM_MODEL", "claude-sonnet-4-5")
    monkeypatch.setenv("PINION_GATEWAY_URL", "https://internal.example.com/v1")
    monkeypatch.setenv("PINION_GATEWAY_API_KEY", "gw-token")
    cfg = providers.build_config_from_env()
    assert cfg.provider == "enterprise-gateway"
    assert cfg.api_base == "https://internal.example.com/v1"
    assert cfg.api_key is not None and cfg.api_key.get_secret_value() == "gw-token"


def test_build_config_from_env_unknown_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PINION_LLM_PROVIDER", "no-such-provider")
    with pytest.raises(LLMConfigError):
        providers.build_config_from_env()


# ---------------------------------------------------------------------------
# resolve_litellm_model: branch routing
# ---------------------------------------------------------------------------


def test_resolve_anthropic() -> None:
    cfg = LLMProviderConfig(
        provider="anthropic",
        model="claude-sonnet-4-5",
        api_key=SecretStr("AK"),
    )
    model_string, kwargs = providers.resolve_litellm_model(cfg)
    assert model_string == "anthropic/claude-sonnet-4-5"
    assert kwargs == {"api_key": "AK"}


def test_resolve_anthropic_missing_key_raises() -> None:
    cfg = LLMProviderConfig(provider="anthropic", model="claude-sonnet-4-5")
    with pytest.raises(LLMConfigError):
        providers.resolve_litellm_model(cfg)


def test_resolve_openai() -> None:
    cfg = LLMProviderConfig(
        provider="openai",
        model="gpt-4o-mini",
        api_key=SecretStr("OK"),
    )
    model_string, kwargs = providers.resolve_litellm_model(cfg)
    assert model_string == "openai/gpt-4o-mini"
    assert kwargs == {"api_key": "OK"}


def test_resolve_gemini() -> None:
    cfg = LLMProviderConfig(
        provider="gemini",
        model="gemini-2.5-flash",
        api_key=SecretStr("AIza-X"),
    )
    model_string, kwargs = providers.resolve_litellm_model(cfg)
    assert model_string == "gemini/gemini-2.5-flash"
    assert kwargs == {"api_key": "AIza-X"}


def test_resolve_gemini_missing_key_raises() -> None:
    cfg = LLMProviderConfig(provider="gemini", model="gemini-2.5-flash")
    with pytest.raises(LLMConfigError) as exc_info:
        providers.resolve_litellm_model(cfg)
    assert "GEMINI_API_KEY" in str(exc_info.value)


def test_resolve_ollama_default_base() -> None:
    cfg = LLMProviderConfig(provider="ollama", model="qwen2.5-coder")
    model_string, kwargs = providers.resolve_litellm_model(cfg)
    assert model_string == "ollama/qwen2.5-coder"
    assert kwargs["api_base"] == "http://localhost:11434"


def test_resolve_enterprise_gateway() -> None:
    """Critical: this is the user-facing branch we must keep alive."""
    cfg = LLMProviderConfig(
        provider="enterprise-gateway",
        model="claude-sonnet-4-5",
        api_base="https://internal.example.com/v1",
        api_key=SecretStr("GW"),
    )
    model_string, kwargs = providers.resolve_litellm_model(cfg)
    # Enterprise gateway is OpenAI-compatible per SPEC §7.2.
    assert model_string == "openai/claude-sonnet-4-5"
    assert kwargs["api_base"] == "https://internal.example.com/v1"
    assert kwargs["api_key"] == "GW"
    assert kwargs["custom_llm_provider"] == "openai"


def test_resolve_enterprise_gateway_missing_url_raises() -> None:
    cfg = LLMProviderConfig(
        provider="enterprise-gateway",
        model="claude-sonnet-4-5",
        api_key=SecretStr("GW"),
    )
    with pytest.raises(LLMConfigError):
        providers.resolve_litellm_model(cfg)


def test_resolve_enterprise_gateway_missing_key_raises() -> None:
    cfg = LLMProviderConfig(
        provider="enterprise-gateway",
        model="claude-sonnet-4-5",
        api_base="https://internal.example.com/v1",
    )
    with pytest.raises(LLMConfigError):
        providers.resolve_litellm_model(cfg)


# ---------------------------------------------------------------------------
# LLMClient.complete: dispatches to litellm.completion with right args
# ---------------------------------------------------------------------------


class _FakeChoice(dict):
    pass


def _fake_completion_factory(
    captured: dict,
    text: str = "ok",
    raise_exc: Exception | None = None,
):
    """Build a stand-in for ``litellm.completion`` that records its kwargs."""

    def fake(**kwargs):
        captured.update(kwargs)
        if raise_exc is not None:
            raise raise_exc
        return {
            "choices": [
                {"message": {"content": text}},
            ]
        }

    return fake


def test_complete_anthropic_routes_through_litellm(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = LLMProviderConfig(
        provider="anthropic",
        model="claude-sonnet-4-5",
        api_key=SecretStr("AK"),
    )
    client = LLMClient(config=cfg)

    captured: dict = {}
    import litellm  # noqa: PLC0415

    monkeypatch.setattr(litellm, "completion", _fake_completion_factory(captured, text="hi"))

    out = client.complete([{"role": "user", "content": "hello"}])
    assert out == "hi"
    assert captured["model"] == "anthropic/claude-sonnet-4-5"
    assert captured["api_key"] == "AK"
    assert captured["messages"] == [{"role": "user", "content": "hello"}]


def test_complete_openai_routes_through_litellm(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = LLMProviderConfig(
        provider="openai",
        model="gpt-4o-mini",
        api_key=SecretStr("sk-OK"),
    )
    client = LLMClient(config=cfg)

    captured: dict = {}
    import litellm  # noqa: PLC0415

    monkeypatch.setattr(litellm, "completion", _fake_completion_factory(captured, text="hi"))

    out = client.complete([{"role": "user", "content": "ping"}])
    assert out == "hi"
    assert captured["model"] == "openai/gpt-4o-mini"
    assert captured["api_key"] == "sk-OK"


def test_complete_gemini_routes_through_litellm(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = LLMProviderConfig(
        provider="gemini",
        model="gemini-2.5-flash",
        api_key=SecretStr("AIza-OK"),
    )
    client = LLMClient(config=cfg)

    captured: dict = {}
    import litellm  # noqa: PLC0415

    monkeypatch.setattr(litellm, "completion", _fake_completion_factory(captured, text="ok"))

    out = client.complete([{"role": "user", "content": "ping"}])
    assert out == "ok"
    assert captured["model"] == "gemini/gemini-2.5-flash"
    assert captured["api_key"] == "AIza-OK"


def test_complete_enterprise_gateway_uses_api_base(monkeypatch: pytest.MonkeyPatch) -> None:
    """Crucial: enterprise-gateway path is reachable AND passes api_base/key correctly."""
    cfg = LLMProviderConfig(
        provider="enterprise-gateway",
        model="claude-sonnet-4-5",
        api_base="https://internal.example.com/v1",
        api_key=SecretStr("GW"),
    )
    client = LLMClient(config=cfg)

    captured: dict = {}
    import litellm  # noqa: PLC0415

    monkeypatch.setattr(litellm, "completion", _fake_completion_factory(captured, text="ok"))

    out = client.complete(
        [{"role": "user", "content": "ping"}],
        response_format="json",
    )
    assert out == "ok"
    assert captured["model"] == "openai/claude-sonnet-4-5"
    assert captured["api_base"] == "https://internal.example.com/v1"
    assert captured["api_key"] == "GW"
    assert captured["custom_llm_provider"] == "openai"
    assert captured["response_format"] == {"type": "json_object"}


def test_complete_wraps_litellm_errors_as_synthesis_error(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = LLMProviderConfig(
        provider="anthropic",
        model="claude-sonnet-4-5",
        api_key=SecretStr("AK"),
    )
    client = LLMClient(config=cfg)

    captured: dict = {}
    import litellm  # noqa: PLC0415

    monkeypatch.setattr(
        litellm,
        "completion",
        _fake_completion_factory(captured, raise_exc=RuntimeError("502 bad gateway")),
    )

    with pytest.raises(SynthesisError) as exc_info:
        client.complete([{"role": "user", "content": "hi"}])
    assert "502" in str(exc_info.value)


# ---------------------------------------------------------------------------
# health_check: never makes a network call
# ---------------------------------------------------------------------------


def test_health_check_anthropic_complete() -> None:
    cfg = LLMProviderConfig(
        provider="anthropic",
        model="claude-sonnet-4-5",
        api_key=SecretStr("AK"),
    )
    info = LLMClient(config=cfg).health_check()
    assert info["ok"] is True
    assert info["provider"] == "anthropic"
    assert info["model"] == "claude-sonnet-4-5"
    assert info["missing"] == []


def test_health_check_openai_missing() -> None:
    cfg = LLMProviderConfig(provider="openai", model="gpt-4o-mini")
    info = LLMClient(config=cfg).health_check()
    assert info["ok"] is False
    assert "OPENAI_API_KEY" in info["missing"]


def test_health_check_gemini_complete() -> None:
    cfg = LLMProviderConfig(
        provider="gemini",
        model="gemini-2.5-flash",
        api_key=SecretStr("AIza"),
    )
    info = LLMClient(config=cfg).health_check()
    assert info["ok"] is True
    assert info["provider"] == "gemini"
    assert info["model"] == "gemini-2.5-flash"
    assert info["missing"] == []


def test_health_check_gemini_missing() -> None:
    cfg = LLMProviderConfig(provider="gemini", model="gemini-2.5-flash")
    info = LLMClient(config=cfg).health_check()
    assert info["ok"] is False
    assert "GEMINI_API_KEY" in info["missing"]


def test_health_check_enterprise_gateway_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = LLMProviderConfig(
        provider="enterprise-gateway",
        model="claude-sonnet-4-5",
        # Deliberately missing both api_base and api_key.
    )
    info = LLMClient(config=cfg).health_check()
    assert info["ok"] is False
    assert "PINION_GATEWAY_URL" in info["missing"]
    assert "PINION_GATEWAY_API_KEY" in info["missing"]


def test_health_check_enterprise_gateway_complete(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = LLMProviderConfig(
        provider="enterprise-gateway",
        model="claude-sonnet-4-5",
        api_base="https://internal.example.com/v1",
        api_key=SecretStr("GW"),
    )
    info = LLMClient(config=cfg).health_check()
    assert info["ok"] is True
    assert info["api_base"] == "https://internal.example.com/v1"


# ---------------------------------------------------------------------------
# Protocol conformance — synthesizer-side duck typing
# ---------------------------------------------------------------------------


def test_llm_client_satisfies_protocol() -> None:
    cfg = LLMProviderConfig(
        provider="anthropic",
        model="claude-sonnet-4-5",
        api_key=SecretStr("AK"),
    )
    client = LLMClient(config=cfg)
    assert isinstance(client, LLMClientProtocol)


def test_from_env_factory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PINION_LLM_PROVIDER", "anthropic")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "AK")
    client = LLMClient.from_env()
    assert client.config.provider == "anthropic"
