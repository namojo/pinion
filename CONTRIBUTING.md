# Contributing to Pinion

Thanks for thinking about contributing — Pinion is small, the design contract is clear, and most contributions are welcome.

## Before you start

1. Read [`docs/SPEC.md`](docs/SPEC.md). It is the single source of truth for module boundaries, interfaces, and refusal rules. PRs that change interfaces should reference the relevant SPEC section in the description.
2. Read [`docs/V2_ROADMAP.md`](docs/V2_ROADMAP.md) if your change touches v2.x territory (class methods, async, mock adapters, diff mode, cache).
3. For non-trivial changes, open an issue first — it saves both of us time.

## Development workflow

```bash
git clone https://github.com/namojo/pinion.git
cd pinion
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

pytest -q                  # full suite (~4s, all 112 must stay green)
ruff check pinion tests    # lint
python -m build            # sanity-check the wheel/sdist
twine check dist/*
```

## What we look for in a PR

- **Tests stay green.** No exceptions for "I'll fix the failing test next".
- **New behaviour comes with new tests.** Unit tests for module-local logic, integration tests when crossing module boundaries.
- **Pydantic-first.** Anything crossing a module boundary must be a Pydantic model from `pinion/models.py`. No ad-hoc dicts.
- **Determinism / LLM separation kept.** Only the synthesizer talks to the LLM. Other modules stay deterministic and testable without an API key.
- **Refusal rules hold.** When Pinion can't guarantee correctness, it raises a domain exception with a clear `hint`. It does not silently degrade.
- **No tightening without flagging.** If your change makes Pinion stricter (refuses more inputs), call it out so users can see it in release notes.

## Coding conventions

- Python 3.11+ syntax (we use union types, `match`, etc.).
- `from __future__ import annotations` at the top of every Python file.
- Module-level docstrings explain *why* the module exists, not just *what* it contains.
- Inline comments only when the *why* is non-obvious — naming should carry the *what*.
- Public API names go into `__all__`.
- Public exceptions inherit from `PinionError` and carry a structured `error_code` + `default_hint`.

## Commit / PR style

- Conventional Commits-ish: `feat:`, `fix:`, `docs:`, `refactor:`, `test:`, `release:`.
- Keep PRs small. One concern per PR. Multi-purpose PRs get split.
- Reference the SPEC section or V2_ROADMAP item your change implements.
- If you add a new public-API surface, add a paragraph to `docs/SPEC.md` (or `V2_ROADMAP.md` for v2.x work) in the same PR.

## Documentation

- English README and User Guide are primary; Korean versions (`README_kr.md`, `docs/USER_GUIDE_kr.md`) need to stay in sync. If you change the English version, please update the Korean version in the same PR (translation help welcome — open an issue if you need a hand).
- Avoid adding domain-specific jargon without a one-line definition.

## Issue triage labels

We tag incoming issues with one of these so contributors can pick easily:
- `good first issue` — small, scoped, well-defined.
- `help wanted` — design is clear, we just need hands.
- `needs design` — open the V2_ROADMAP open-questions discussion before coding.
- `regression` — was working in a previous version. Highest priority.

## Code of Conduct

By participating, you agree to abide by [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md).

## Security

If you find a security issue, please follow [`SECURITY.md`](SECURITY.md) — do not open a public issue.

## Licence

By contributing, you agree your contribution is licensed under Apache 2.0 (see [`LICENSE`](LICENSE)).
