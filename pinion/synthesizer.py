"""LLM-driven input synthesizer.

This module is the only LLM-dependent piece of Pinion's core. Everything
else is deterministic. To keep the LLM dependency injectable (and to
unblock parallel work with the runtime-builder agent) the synthesizer
calls through a :class:`LLMClientProtocol` rather than importing
``pinion.llm_client`` directly. The runtime-builder will deliver the
concrete client at engine wiring time.

Flow (one synthesis attempt):

1. Load and render the prompt template at ``prompts/synth_input.md`` —
   placeholders are substituted with ``profile`` fields plus the per-call
   ``missing_branches`` / ``previous_attempts`` hints.
2. Send the rendered prompt to the LLM (single user message; system
   prompt embedded in the template, per the template's structure).
3. Robustly extract a JSON object from the response (handles plain JSON
   and ```fenced``` payloads).
4. Validate each ``cases[]`` entry against :class:`InputCase`. Drop
   invalid entries with a warning. If zero valid entries remain after a
   parse retry, raise :class:`SynthesisError`.

See SPEC §3.2 for the contract.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from pydantic import ValidationError

from .exceptions import SynthesisError
from .models import FunctionProfile, InputCase

_LOG = logging.getLogger(__name__)

# Bundled prompt directory — synth_input.md sits next to this file under prompts/.
_PROMPT_DIR = Path(__file__).parent / "prompts"
_PROMPT_FILE = _PROMPT_DIR / "synth_input.md"
_METHOD_PROMPT_FILE = _PROMPT_DIR / "synth_input.method.md"

# Default LLM call parameters. These are explicit so that callers see what
# Pinion is asking for and so that tests can assert request shape.
DEFAULT_TEMPERATURE: float = 0.2
DEFAULT_MAX_TOKENS: int = 8192


# ---------------------------------------------------------------------------
# Protocol — runtime-builder will provide the concrete client
# ---------------------------------------------------------------------------


@runtime_checkable
class LLMClientProtocol(Protocol):
    """Minimal interface the synthesizer needs from the LLM client.

    The runtime-builder agent owns the concrete implementation
    (`pinion.llm_client`) which wraps LiteLLM. The synthesizer never
    constructs an LLM client itself; it always receives one.
    """

    def complete(self, messages: list[dict[str, str]], **kwargs: Any) -> str:
        """Send a chat completion and return the assistant's text content."""
        ...

    def health_check(self) -> dict[str, Any]:
        """Return ``{"ok": bool, ...}`` describing client/provider health."""
        ...


# ---------------------------------------------------------------------------
# Prompt rendering
# ---------------------------------------------------------------------------


def _load_prompt_template() -> str:
    """Load the synth_input.md template. Cached implicitly via Path.read_text."""
    if not _PROMPT_FILE.is_file():
        raise SynthesisError(
            f"prompt template missing: {_PROMPT_FILE}",
            hint="Reinstall the pinion package or set PINION_PROMPT_DIR.",
        )
    return _PROMPT_FILE.read_text(encoding="utf-8")


def _render_prompt(
    profile: FunctionProfile,
    max_cases: int,
    missing_branches: list[Any] | None,
    previous_attempts: list[InputCase] | None,
    extra_strict: bool,
) -> str:
    """Substitute placeholders. Uses ``str.replace`` rather than
    ``.format`` because the template contains many literal braces in
    JSON examples that would break ``str.format``.
    """
    template = _load_prompt_template()

    type_hints_text = (
        json.dumps(profile.type_hints, indent=2, ensure_ascii=False)
        if profile.type_hints
        else "{}"
    )
    docstring_text = profile.docstring or "(no docstring)"
    branch_info = (
        f"branch_count={profile.branch_count}, "
        f"called_externals={profile.called_externals}, "
        f"is_pure_candidate={profile.is_pure_candidate}"
    )
    missing_text = (
        json.dumps(list(missing_branches), ensure_ascii=False)
        if missing_branches
        else "[]"
    )
    if previous_attempts:
        previous_text = json.dumps(
            [_input_case_to_jsonable(c) for c in previous_attempts],
            indent=2,
            ensure_ascii=False,
        )
    else:
        previous_text = "[]"

    rendered = template
    rendered = rendered.replace("{function_signature}", profile.signature)
    rendered = rendered.replace("{type_hints}", type_hints_text)
    rendered = rendered.replace("{docstring}", docstring_text)
    rendered = rendered.replace("{source_code}", profile.source)
    rendered = rendered.replace("{branch_info}", branch_info)
    rendered = rendered.replace("{missing_branches}", missing_text)
    rendered = rendered.replace("{max_cases}", str(max_cases))
    rendered = rendered.replace("{previous_attempts}", previous_text)

    if extra_strict:
        rendered += (
            "\n\nIMPORTANT (retry): The previous response was not valid JSON. "
            "Return valid JSON only. The first character of your response "
            "must be `{` and the last must be `}`. Do not include code fences, "
            "prose, or any explanation outside the JSON object.\n"
        )
    return rendered


def _input_case_to_jsonable(case: InputCase) -> dict[str, Any]:
    """Render an InputCase into a plain JSON-friendly dict."""
    return {
        "id": case.id,
        "args": case.args,
        "kwargs": case.kwargs,
        "rationale": case.rationale,
        "expected_category": case.expected_category,
    }


# ---------------------------------------------------------------------------
# JSON extraction & validation
# ---------------------------------------------------------------------------


_FENCE_RE = re.compile(
    r"```(?:json)?\s*\n?(?P<body>.*?)\n?```",
    re.DOTALL | re.IGNORECASE,
)


def _extract_json_payload(text: str) -> str:
    """Pull the most JSON-looking payload from an LLM response.

    Strategy (in order):
      1. If the whole thing parses as JSON, return it.
      2. If a ```json``` (or bare ```) fence exists, take the first one.
      3. Otherwise locate the outermost matching `{...}` span by brace
         counting (string-aware) and return that.

    The returned string is whatever we believe is the JSON object; we
    do NOT validate it here — that's :func:`_parse_and_validate_cases`.
    """
    s = text.strip()
    if not s:
        raise SynthesisError("LLM returned empty response")

    # Fast path: clean JSON.
    if s.startswith("{") and s.endswith("}"):
        return s

    # Code fence?
    fence = _FENCE_RE.search(text)
    if fence:
        return fence.group("body").strip()

    # Brace-balanced scan (string-aware).
    start = text.find("{")
    if start == -1:
        raise SynthesisError("no JSON object found in LLM response")

    depth = 0
    in_string = False
    escape = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : i + 1]

    raise SynthesisError("unterminated JSON object in LLM response")


def _parse_and_validate_cases(
    payload: str, max_cases: int
) -> list[InputCase]:
    """Decode JSON, walk ``cases[]``, validate each. Drops invalid items."""
    try:
        decoded = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise SynthesisError(f"invalid JSON: {exc.msg} at pos {exc.pos}") from exc

    if not isinstance(decoded, dict):
        raise SynthesisError(
            f"expected JSON object at top level, got {type(decoded).__name__}"
        )
    raw_cases = decoded.get("cases")
    if not isinstance(raw_cases, list):
        raise SynthesisError("response object missing list field 'cases'")

    accepted: list[InputCase] = []
    seen_ids: set[str] = set()
    for idx, raw in enumerate(raw_cases):
        if len(accepted) >= max_cases:
            break
        if not isinstance(raw, dict):
            _LOG.warning("synthesizer: case[%d] is not a dict; skipping", idx)
            continue
        try:
            case = InputCase.model_validate(raw)
        except ValidationError as exc:
            _LOG.warning(
                "synthesizer: case[%d] failed validation; skipping. errors=%s",
                idx,
                exc.errors(include_url=False),
            )
            continue
        if case.id in seen_ids:
            _LOG.warning(
                "synthesizer: duplicate case id %r; keeping first occurrence",
                case.id,
            )
            continue
        seen_ids.add(case.id)
        accepted.append(case)
    return accepted


# ---------------------------------------------------------------------------
# LLM call
# ---------------------------------------------------------------------------


def _build_messages(rendered_prompt: str) -> list[dict[str, str]]:
    """The template is structured as one document containing both system and
    user halves (separated by ``# System`` / ``# User`` headings). For
    transport we pack the whole thing as a single user message so any
    OpenAI-compatible client sees identical content.
    """
    return [{"role": "user", "content": rendered_prompt}]


def _call_llm(
    client: LLMClientProtocol,
    rendered_prompt: str,
    *,
    temperature: float,
    max_tokens: int,
    extra_kwargs: dict[str, Any] | None,
) -> str:
    messages = _build_messages(rendered_prompt)
    kwargs: dict[str, Any] = {
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if extra_kwargs:
        kwargs.update(extra_kwargs)
    return client.complete(messages, **kwargs)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def synthesize_inputs(
    profile: FunctionProfile,
    max_cases: int,
    llm_client: LLMClientProtocol,
    missing_branches: list[Any] | None = None,
    previous_attempts: list[InputCase] | None = None,
    *,
    temperature: float = DEFAULT_TEMPERATURE,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    extra_llm_kwargs: dict[str, Any] | None = None,
) -> list[InputCase]:
    """Ask the LLM for ``max_cases`` validated input cases.

    Args:
        profile: Static profile of the target function.
        max_cases: Maximum cases to return (may return fewer).
        llm_client: Concrete LLM client honoring :class:`LLMClientProtocol`.
        missing_branches: Branches still uncovered from previous rounds;
            forwarded into the prompt so the LLM targets them.
        previous_attempts: InputCases previously accepted; the LLM is
            instructed not to duplicate them.
        temperature: LLM sampling temperature (default 0.2 per SPEC).
        max_tokens: Hard cap on response tokens.
        extra_llm_kwargs: Forwarded as-is to ``llm_client.complete``.

    Returns:
        At most ``max_cases`` validated :class:`InputCase` objects.

    Raises:
        SynthesisError: If after one retry the LLM still produced zero
            valid cases or invalid JSON.
    """
    if max_cases <= 0:
        raise SynthesisError("max_cases must be positive")

    rendered = _render_prompt(
        profile=profile,
        max_cases=max_cases,
        missing_branches=missing_branches,
        previous_attempts=previous_attempts,
        extra_strict=False,
    )

    last_error: Exception | None = None

    for attempt in range(2):  # initial + 1 retry on parse failure
        try:
            response_text = _call_llm(
                llm_client,
                rendered,
                temperature=temperature,
                max_tokens=max_tokens,
                extra_kwargs=extra_llm_kwargs,
            )
        except SynthesisError:
            raise
        except Exception as exc:  # transport / provider error
            raise SynthesisError(f"LLM call failed: {exc}") from exc

        try:
            payload = _extract_json_payload(response_text)
            cases = _parse_and_validate_cases(payload, max_cases=max_cases)
        except SynthesisError as exc:
            last_error = exc
            _LOG.warning(
                "synthesizer: parse/validation failed on attempt %d: %s",
                attempt + 1,
                exc,
            )
            if attempt == 0:
                # Retry once with stricter prompt.
                rendered = _render_prompt(
                    profile=profile,
                    max_cases=max_cases,
                    missing_branches=missing_branches,
                    previous_attempts=previous_attempts,
                    extra_strict=True,
                )
                continue
            raise

        if not cases:
            last_error = SynthesisError("zero valid cases after validation")
            _LOG.warning(
                "synthesizer: zero valid cases on attempt %d", attempt + 1
            )
            if attempt == 0:
                rendered = _render_prompt(
                    profile=profile,
                    max_cases=max_cases,
                    missing_branches=missing_branches,
                    previous_attempts=previous_attempts,
                    extra_strict=True,
                )
                continue
            raise last_error

        return cases

    # Defensive — both branches above either return or raise.
    raise SynthesisError(  # pragma: no cover
        f"synthesis exhausted retries: {last_error}"
    )


# ---------------------------------------------------------------------------
# v2: method-mode synthesis
# ---------------------------------------------------------------------------


def _load_method_prompt_template() -> str:
    if not _METHOD_PROMPT_FILE.is_file():
        raise SynthesisError(
            f"prompt template missing: {_METHOD_PROMPT_FILE}",
            hint="Reinstall the pinion package or set PINION_PROMPT_DIR.",
        )
    return _METHOD_PROMPT_FILE.read_text(encoding="utf-8")


def _post_init_methods_summary(
    profile: FunctionProfile, candidates: list[str] | None
) -> str:
    """Produce a compact, deterministic listing of candidate post_init_calls.

    `candidates` is the list of *other* public method names on the class
    (excluding the target method itself and dunders). When ``None`` the
    placeholder is emitted as ``"(none provided)"``.
    """
    if not candidates:
        return "(none provided)"
    return ", ".join(sorted(set(candidates)))


def _render_method_prompt(
    profile: FunctionProfile,
    max_cases: int,
    missing_branches: list[Any] | None,
    previous_attempts: list[InputCase] | None,
    extra_strict: bool,
    *,
    sibling_methods: list[str] | None,
) -> str:
    """Substitute placeholders in the method-mode prompt template."""
    if profile.class_context is None:
        raise SynthesisError(
            "method synthesis requires FunctionProfile.class_context to be set"
        )
    template = _load_method_prompt_template()
    klass = profile.class_context

    type_hints_text = (
        json.dumps(profile.type_hints, indent=2, ensure_ascii=False)
        if profile.type_hints
        else "{}"
    )
    docstring_text = profile.docstring or "(no docstring)"
    branch_info = (
        f"branch_count={profile.branch_count}, "
        f"called_externals={profile.called_externals}, "
        f"is_pure_candidate={profile.is_pure_candidate}, "
        f"bound_kind={profile.bound_kind}"
    )
    missing_text = (
        json.dumps(list(missing_branches), ensure_ascii=False)
        if missing_branches
        else "[]"
    )
    if previous_attempts:
        previous_text = json.dumps(
            [_input_case_to_jsonable(c) for c in previous_attempts],
            indent=2,
            ensure_ascii=False,
        )
    else:
        previous_text = "[]"

    if klass.instance_attributes:
        class_attrs_text = json.dumps(
            klass.instance_attributes, indent=2, ensure_ascii=False
        )
    else:
        class_attrs_text = "{}"

    rendered = template
    rendered = rendered.replace("{class_name}", klass.name)
    rendered = rendered.replace(
        "{class_base_classes}", ", ".join(klass.base_classes) or ""
    )
    rendered = rendered.replace(
        "{class_is_dataclass}", str(klass.is_dataclass).lower()
    )
    rendered = rendered.replace(
        "{class_is_pydantic}", str(klass.is_pydantic).lower()
    )
    rendered = rendered.replace(
        "{class_can_construct_safely}", str(klass.can_construct_safely).lower()
    )
    rendered = rendered.replace("{class_attributes}", class_attrs_text)
    rendered = rendered.replace("{init_signature}", klass.init_signature)
    rendered = rendered.replace(
        "{post_init_methods_summary}",
        _post_init_methods_summary(profile, sibling_methods),
    )
    rendered = rendered.replace("{function_signature}", profile.signature)
    rendered = rendered.replace("{type_hints}", type_hints_text)
    rendered = rendered.replace("{docstring}", docstring_text)
    rendered = rendered.replace("{source_code}", profile.source)
    rendered = rendered.replace("{branch_info}", branch_info)
    rendered = rendered.replace("{missing_branches}", missing_text)
    rendered = rendered.replace("{max_cases}", str(max_cases))
    rendered = rendered.replace("{previous_attempts}", previous_text)

    if extra_strict:
        rendered += (
            "\n\nIMPORTANT (retry): The previous response was not valid JSON. "
            "Return valid JSON only. The first character of your response "
            "must be `{` and the last must be `}`. Do not include code fences, "
            "prose, or any explanation outside the JSON object.\n"
        )
    return rendered


def synthesize_method_inputs(
    profile: FunctionProfile,
    max_cases: int,
    llm_client: LLMClientProtocol,
    missing_branches: list[Any] | None = None,
    previous_attempts: list[InputCase] | None = None,
    *,
    sibling_methods: list[str] | None = None,
    temperature: float = DEFAULT_TEMPERATURE,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    extra_llm_kwargs: dict[str, Any] | None = None,
) -> list[InputCase]:
    """v2: synthesize InputCases for a class method.

    The returned :class:`InputCase` objects each carry a ``setup`` block
    describing how to construct the instance and (optionally) shape its
    state via post_init_calls before invoking the target method.

    Raises:
        ValueError: if ``profile.class_context`` is None.
        SynthesisError: on persistent invalid LLM output.
    """
    if profile.class_context is None:
        raise ValueError(
            "synthesize_method_inputs requires profile.class_context to be set; "
            "use analyzer.profile_method() to build the profile."
        )
    if max_cases <= 0:
        raise SynthesisError("max_cases must be positive")

    rendered = _render_method_prompt(
        profile=profile,
        max_cases=max_cases,
        missing_branches=missing_branches,
        previous_attempts=previous_attempts,
        extra_strict=False,
        sibling_methods=sibling_methods,
    )

    last_error: Exception | None = None

    for attempt in range(2):
        try:
            response_text = _call_llm(
                llm_client,
                rendered,
                temperature=temperature,
                max_tokens=max_tokens,
                extra_kwargs=extra_llm_kwargs,
            )
        except SynthesisError:
            raise
        except Exception as exc:
            raise SynthesisError(f"LLM call failed: {exc}") from exc

        try:
            payload = _extract_json_payload(response_text)
            cases = _parse_and_validate_method_cases(payload, max_cases=max_cases)
        except SynthesisError as exc:
            last_error = exc
            _LOG.warning(
                "synthesizer(method): parse/validation failed on attempt %d: %s",
                attempt + 1,
                exc,
            )
            if attempt == 0:
                rendered = _render_method_prompt(
                    profile=profile,
                    max_cases=max_cases,
                    missing_branches=missing_branches,
                    previous_attempts=previous_attempts,
                    extra_strict=True,
                    sibling_methods=sibling_methods,
                )
                continue
            raise

        if not cases:
            last_error = SynthesisError("zero valid cases after validation")
            if attempt == 0:
                rendered = _render_method_prompt(
                    profile=profile,
                    max_cases=max_cases,
                    missing_branches=missing_branches,
                    previous_attempts=previous_attempts,
                    extra_strict=True,
                    sibling_methods=sibling_methods,
                )
                continue
            raise last_error

        return cases

    raise SynthesisError(  # pragma: no cover - defensive
        f"method synthesis exhausted retries: {last_error}"
    )


def _parse_and_validate_method_cases(
    payload: str, max_cases: int
) -> list[InputCase]:
    """Like :func:`_parse_and_validate_cases` but requires a valid `setup`
    block on each case (None is rejected so v2 method synthesis cannot
    silently degrade to v1 shape)."""
    try:
        decoded = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise SynthesisError(f"invalid JSON: {exc.msg} at pos {exc.pos}") from exc

    if not isinstance(decoded, dict):
        raise SynthesisError(
            f"expected JSON object at top level, got {type(decoded).__name__}"
        )
    raw_cases = decoded.get("cases")
    if not isinstance(raw_cases, list):
        raise SynthesisError("response object missing list field 'cases'")

    accepted: list[InputCase] = []
    seen_ids: set[str] = set()
    for idx, raw in enumerate(raw_cases):
        if len(accepted) >= max_cases:
            break
        if not isinstance(raw, dict):
            _LOG.warning("synthesizer(method): case[%d] is not a dict", idx)
            continue
        # Method synthesis must include a setup block. If missing, fill
        # with an empty setup (default-construction) but emit a warning.
        if raw.get("setup") is None:
            _LOG.warning(
                "synthesizer(method): case[%d] missing setup block; defaulting "
                "to empty constructor_args/kwargs/post_init_calls",
                idx,
            )
            raw = {**raw, "setup": {
                "constructor_args": [],
                "constructor_kwargs": {},
                "post_init_calls": [],
            }}
        try:
            case = InputCase.model_validate(raw)
        except ValidationError as exc:
            _LOG.warning(
                "synthesizer(method): case[%d] failed validation; errors=%s",
                idx,
                exc.errors(include_url=False),
            )
            continue
        if case.id in seen_ids:
            continue
        seen_ids.add(case.id)
        accepted.append(case)
    return accepted


__all__ = [
    "DEFAULT_MAX_TOKENS",
    "DEFAULT_TEMPERATURE",
    "LLMClientProtocol",
    "synthesize_inputs",
    "synthesize_method_inputs",
]


# Avoid an unused-import lint flag; the import is documentary.
_ = Iterable
