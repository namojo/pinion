## What this PR changes

<!-- One-paragraph summary of the change. Lead with the user-facing impact. -->

## Why

<!-- Link the issue or roadmap entry. If neither exists, explain the motivation. -->

## How

<!-- Brief tour of the implementation. Mention any non-obvious decisions. -->

## SPEC / V2_ROADMAP touch-points

<!-- If this PR changes interfaces, point at the SPEC section (or V2_ROADMAP item) it implements / amends. If it doesn't touch the contract, just say "none". -->

## Checklist

- [ ] `pytest -q` is green (all 112+ tests pass).
- [ ] `ruff check pinion tests` is clean.
- [ ] New behaviour has tests; refusal paths have refusal tests.
- [ ] Pydantic models are the only cross-module data shape (no ad-hoc dicts).
- [ ] If interfaces changed, `docs/SPEC.md` (or `docs/V2_ROADMAP.md`) is updated in this PR.
- [ ] If user-facing behaviour changed, README and USER_GUIDE (English **and** Korean) are updated.
- [ ] No API keys, secrets, or tokens are present in the diff.
- [ ] If this is a release-worthy change, the version is bumped in `pyproject.toml` **and** `pinion/__init__.py::__version__`.

## Anything else

<!-- Backwards-compat notes, follow-ups, screenshots, etc. -->
