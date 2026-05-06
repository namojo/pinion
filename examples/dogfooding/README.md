# Pinion Dogfooding Report

> **Run date:** 2026-05-06 · **Provider:** `gemini/gemini-2.5-flash` · **Pinion version:** v0.1.0 + v2.0

We pointed Pinion at Pinion. Two real targets:

| # | Mode | Target | Result |
|---|---|---|---|
| 1 | v1 (function) | `pinion.providers.resolve_litellm_model` (extracted) | 20 cases / coverage 7% line, 5% branch — *revealed two limitations* |
| 2 | v2.0 (method) | `examples.demo_legacy_class.Cart.total` | 8 cases / coverage 100% line, 100% branch — *revealed one limitation* |

This document reports both runs honestly, including the limitations the dogfooding surfaced. The point of dogfooding is not "the tool worked perfectly," it is "the tool worked, and here is exactly where it does not."

---

## 1. v1 dogfooding — `resolve_litellm_model`

### Setup

```bash
export PINION_LLM_PROVIDER=gemini
export GOOGLE_API_KEY="..."

python3 -m pinion characterize \
    examples/dogfooding/pinion_resolve_extracted.py \
    --function resolve_litellm_model \
    --out examples/dogfooding/test_resolve_litellm_model_pinned.py \
    --max-cases 10 --coverage-threshold 0.7 --max-rounds 2
```

### What we found out before we even started — limitation A

We initially tried to point Pinion directly at `pinion/providers.py`. It refused with:

```
ImportError: attempted relative import with no known parent package
```

`pinion/providers.py` uses `from .exceptions import LLMConfigError`. Pinion's coverage helper loads target files via `importlib.util.spec_from_file_location`, which strips the package context, so any production module that uses `from .x import y` cannot be characterized today.

**Workaround used:** we extracted `resolve_litellm_model` and its three dependencies (`LLMConfigError`, `LLMProviderConfig`, `SecretStr`-stand-in) into a single self-contained file at `examples/dogfooding/pinion_resolve_extracted.py`. The function body is **byte-identical** to production; only the imports changed.

**Tracked in V2_ROADMAP** as a v2.4 cache-time package-aware loader item.

### What happened during synthesis — limitation B

Gemini's first response truncated at 4096 output tokens. The synthesizer's retry logic kicked in but the second attempt also truncated. We bumped `DEFAULT_MAX_TOKENS` from 4096 to 8192 in `pinion/synthesizer.py` and re-ran. The fix is now permanent for all users.

**Lesson:** a 5-branch routing function with structured JSON output and rationale strings can blow past 4 K output tokens easily. 8 K is a saner default.

### What the LLM produced — limitation C

After the max-tokens fix, Gemini produced 20 input cases across two synthesis rounds. **All 20 tests pass.** But the coverage report is brutal:

```
Coverage : lines 2/27, branches 2/39, sufficient=False
```

Why? Look at one of the synthesized cases:

```python
def test_resolve_litellm_model__normal_anthropic_valid_config():
    # rationale: Tests a valid Anthropic configuration with a model and API key.
    # category : normal
    with pytest.raises(AttributeError):
        resolve_litellm_model(
            {'provider': 'anthropic', 'model': 'claude-3-opus-20240229',
             'api_key': 'sk-anthropic-test-key', 'api_base': None}
        )
```

The LLM passed a **`dict`** — not a `LLMProviderConfig` instance. `resolve_litellm_model` accesses `config.provider`, hits `AttributeError`, and the test pins exactly that exception. **The pin is technically correct.** It's also useless: it pins a guard against type-misuse, never reaches the routing logic that's the actual point of the function.

This is the JSON-only input contract limitation. `InputCase.args` and `kwargs` carry JSON-serialisable values. There is no way for the LLM to express *"and now construct this typed object."* For production functions that take typed-class inputs (like every Pydantic-model-accepting function in modern Python), the JSON contract degrades to "pin the type guard."

**Tracked in V2_ROADMAP** as the motivator for v2.2 (mock adapters / rich values) — see Builder Note #6 from the v2.0 implementation pass.

### Honest verdict on run 1

Pinion did exactly what it promised: it pinned the **observed behaviour** of `resolve_litellm_model` against the inputs the LLM could legally produce. The observed behaviour was uniformly "raises `AttributeError`," which is true and uninteresting. To meaningfully characterize this function we need v2.2.

The *finding* — "Pinion v1 cannot meaningfully characterize functions that take typed-class arguments" — is exactly what dogfooding is for. We caught it on day one.

---

## 2. v2.0 dogfooding — `Cart.total`

### Setup

```bash
python3 -m pinion characterize \
    examples/demo_legacy_class.py \
    --class Cart --method total \
    --out examples/dogfooding/test_cart_total_pinned.py \
    --max-cases 8 --coverage-threshold 0.7 --max-rounds 2
```

`Cart` is a plain class with `__init__(currency='USD')`, mutating helpers `add_item`, `apply_discount`, and the target method `total`. Its constructor and helpers take JSON-friendly types (str / int / float), so the JSON-only-input limitation from run 1 does **not** apply.

### What worked

Gemini synthesized 8 input cases on the first synthesis round. The engine reported:

```
[pinion] total: 8 cases, line 100%, branch 100%, rounds 1
```

The emitter generated 8 fixtures (one per unique `setup` hash), each constructing a `Cart` and replaying the LLM-chosen `add_item` / `apply_discount` calls before invoking `total()`. Example:

```python
@pytest.fixture
def _pinion_total_setup_42c8e32580():
    instance = Cart()
    instance.add_item('apple', 2, 1.5)
    instance.add_item('banana', 3, 0.75)
    instance.apply_discount(0.1)
    return instance


def test_total__cart_with_items_and_discount(_pinion_total_setup_42c8e32580):
    instance = _pinion_total_setup_42c8e32580
    assert instance.total() == 4.73
```

The setup-hash fixture grouping (one of the v2.0 DoD items) is working as designed: cases that share the same `MethodSetup` reuse the same fixture instead of being constructed twice.

### What broke — limitation D

**6/8 tests pass. 2 error.** The two errors are real and informative:

1. `test_total__cart_with_items_over_100_percent_discount` — the LLM put `apply_discount(1.1)` in `post_init_calls`. `Cart.apply_discount` legitimately raises `ValueError("rate must be in [0, 1]")`. The fixture itself errors out before `total()` is ever invoked.
2. `test_total__cart_with_zero_quantity_item` — the LLM put `add_item('bread', 0, 2.5)` in `post_init_calls`. `Cart.add_item` legitimately raises `ValueError("quantity must be positive")`. Same fixture failure mode.

The sandbox captured both as exceptions. The emitter, seeing an exception in the capture, generated a `with pytest.raises(ValueError): instance.total()` block. **But the exception was raised during setup, not during `total()`.** Wrapping `total()` in `pytest.raises` doesn't help — the raise happens at the `apply_discount(1.1)` line in the fixture, never reaching the test body.

This is a v2.0 emission bug. The fix has two parts:

1. **Sandbox** should distinguish "exception raised during setup" from "exception raised during target method" — currently both end up in `BehaviorCapture.exception_*`.
2. **Emitter** should either (a) skip cases where the exception was during setup, marking them in a comment, or (b) emit a test that asserts the setup itself raises. Option (b) is more useful but requires the additional capture metadata from (1).

We are filing this as **v2.0.1 hotfix work**. The mitigation today is operational: when running `pinion characterize` on a class with mutating helpers, review the synthesized fixtures. If a fixture's helper calls would obviously raise in production, regenerate with `--temperature 0.0` to get a more conservative LLM, or trim post-init calls to known-good values.

### Honest verdict on run 2

v2.0 works. It correctly profiles `Cart`, drives instance setup, executes methods in the sandbox, measures coverage including method-level branches, emits parameterised pytest with shared fixtures. **For 6 of 8 cases, the pinned tests reproduce real Cart behaviour to two decimal places.** The two failures are an emission-side mismatch we can fix without touching the synthesis or the sandbox.

This is exactly the kind of finding dogfooding is supposed to surface: a real bug in the new code path, found by *using* it, not by reading specs.

---

## What we changed because of dogfooding

| Change | File | Reason |
|---|---|---|
| `DEFAULT_MAX_TOKENS: 4096 → 8192` | `pinion/synthesizer.py` | Gemini truncated long routing-function responses |
| New "limitation found via dogfooding" entries | `docs/V2_ROADMAP.md` | Captured for v2.0.1 / v2.2 / v2.4 follow-up |
| New report (this file) | `examples/dogfooding/README.md` | Public record of the run, warts and all |

## What we did NOT change

The two failing cases on `Cart.total` are **not** silenced or tweaked. They are committed to the repo as evidence of the v2.0.1 issue. When we ship the fix, the regenerated tests will pass and we will diff against this snapshot to prove the fix works.

---

## Reproducing this report

Both runs are deterministic enough to reproduce under the same provider/model combination. With Gemini's free tier:

```bash
export PINION_LLM_PROVIDER=gemini
export GOOGLE_API_KEY="<your free AI Studio key>"

# v1 dogfooding
python3 -m pinion characterize \
    examples/dogfooding/pinion_resolve_extracted.py \
    --function resolve_litellm_model \
    --out examples/dogfooding/test_resolve_litellm_model_pinned.py \
    --max-cases 10 --coverage-threshold 0.7 --max-rounds 2

# v2 dogfooding
python3 -m pinion characterize \
    examples/demo_legacy_class.py \
    --class Cart --method total \
    --out examples/dogfooding/test_cart_total_pinned.py \
    --max-cases 8 --coverage-threshold 0.7 --max-rounds 2
```

Total wall-clock for both: ~70 seconds. Total cost: $0 (both runs fit inside Gemini's free tier).
