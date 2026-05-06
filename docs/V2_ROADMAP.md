# Pinion v2 Roadmap & Design

> **Status:** design draft, post-v1 release. Implementation begins after v1 stabilises and the first wave of user feedback lands.

This document expands the bullet roadmap in [`SPEC.md` §13](SPEC.md) into concrete, buildable design notes for the v2 capability set. It is the contract for the next major version.

---

## Design principles carried over from v1

These constraints stay non-negotiable in v2:

1. **Determinism / LLM separation.** Anything that can be done deterministically (AST, sandbox, coverage, emission) stays out of the LLM. The LLM only synthesizes inputs and produces structured rationales.
2. **Honest scope.** When v2 cannot guarantee correctness for a class of code, it refuses or warns — never silently degrades.
3. **Provider-agnostic.** All five v1 providers continue to work without code changes. New features must work with at least Anthropic, OpenAI, and Gemini.
4. **Backwards-compatible CLI / MCP.** v1 commands and MCP tool signatures keep working unchanged. New capabilities are additive (new flags, new tools), never destructive.
5. **Single Pydantic source of truth.** All new shapes go into `models.py`. No ad-hoc dicts crossing module boundaries.

---

## v2.0 — Class methods & instance state

### Problem

v1 refuses class methods because instance state makes input synthesis ambiguous: the LLM has no way to construct a representative `self`, and the sandbox can't safely run arbitrary `__init__` chains.

### Approach

Introduce a **two-stage profile** for methods:

1. **Class profile** — analyzer extracts the class-level fields (annotated attributes, `__init__` signature, `__slots__`) in addition to the method.
2. **Method profile** — augmented `FunctionProfile` carrying a `class_context: ClassProfile | None` field.

The synthesizer prompt template `synth_input.method.md` (per-target variant of `synth_input.md`) instructs the LLM to produce input cases that include a `setup` block describing how to construct an instance:

```json
{
  "id": "normal_default",
  "setup": {
    "constructor_args": [],
    "constructor_kwargs": {"strict": true},
    "post_init_calls": [
      {"method": "configure", "args": ["utf-8"], "kwargs": {}}
    ]
  },
  "args": ["Hello World"],
  "kwargs": {},
  "rationale": "default config + plain ASCII input",
  "expected_category": "normal"
}
```

The sandbox driver gains a new mode that:
- Imports the class
- Calls `__init__(*setup.constructor_args, **setup.constructor_kwargs)`
- Replays each `post_init_calls` entry in order
- Then invokes the target method with the synthesized `args`/`kwargs`
- Captures behaviour as in v1

### New / modified models

```python
class ClassProfile(BaseModel):
    name: str
    init_signature: str
    init_args: list[ArgSpec]
    instance_attributes: dict[str, str]   # name -> annotation
    base_classes: list[str]
    is_dataclass: bool
    is_pydantic: bool
    can_construct_safely: bool            # heuristic: pure __init__?

class MethodSetup(BaseModel):
    constructor_args: list[Any] = []
    constructor_kwargs: dict[str, Any] = {}
    post_init_calls: list[PostInitCall] = []

class PostInitCall(BaseModel):
    method: str
    args: list[Any] = []
    kwargs: dict[str, Any] = {}

# InputCase gains:
#   setup: MethodSetup | None
# FunctionProfile gains:
#   class_context: ClassProfile | None
#   bound_kind: Literal["function", "method", "classmethod", "staticmethod"]
```

### CLI / MCP additions

- `pinion characterize foo.py --class MyClass --method bar --out tests/...`
- `pinion characterize foo.py --class MyClass` (all public methods)
- New MCP tool: `characterize_method(file_path, class_name, method_name, ...)`
- `--allow-stateful` flag: required for methods whose instance attributes are mutated by other methods (without it, only methods on freshly-constructed instances are characterized).

### Refusal rules (carried-over honesty)

- `__init__` requiring file/network IO → refused unless `--allow-impure`
- Abstract base classes → refused
- Metaclass-heavy classes (custom `__new__`, `__init_subclass__`) → warned and refused by default
- Methods that depend on threading / asyncio context state → out of scope (deferred to v2.1 async support)

### Definition of Done

- [ ] Analyzer accepts `--class` and produces `ClassProfile`
- [ ] Synthesizer accepts and emits `setup` blocks
- [ ] Sandbox driver runs setup → method → capture
- [ ] Emitter produces pytest fixtures for shared setups (`@pytest.fixture` per `setup` hash)
- [ ] At least 3 demo classes exercised end-to-end (one dataclass, one pydantic, one plain class)
- [ ] User guide section: "Characterizing class methods"

---

## v2.1 — Async functions

### Problem

v1 explicitly refuses `async def`. Async-heavy modern codebases (FastAPI, asyncpg, httpx) are a major use case.

### Approach

The challenge is **environment isolation under asyncio**. Solution:

1. Analyzer detects async, sets `FunctionProfile.is_async = True`.
2. Sandbox driver wraps each invocation in a fresh event loop:
   ```python
   loop = asyncio.new_event_loop()
   try:
       result = loop.run_until_complete(target(*args, **kwargs))
   finally:
       loop.close()
   ```
3. Coverage measurement extends to async via `coverage.py`'s built-in async support (already supported in 7.x).
4. Emitter produces tests using `@pytest.mark.asyncio` (auto-detects pytest-asyncio plugin presence; falls back to manual `loop.run_until_complete` wrapping with a comment).

### Out of scope for v2.1

- Async generators (`async def` returning `AsyncIterator`) — refused
- Tasks already scheduled outside the function under test — refused
- `asyncio.gather` orchestrators with side effects — flagged

### DoD

- [ ] `is_async` profile field plumbed end-to-end
- [ ] Demo: characterize an `async def fetch_or_404` against a stub `aiohttp` session
- [ ] Generated pytest passes both with and without `pytest-asyncio` installed (clear error if missing)

---

## v2.2 — User-supplied mock adapters

### Problem

Real-world legacy code touches the world: a function reads from a database, calls an HTTP service, opens a file. v1 refuses all of these. v2.2 lets the user describe how to mock each external boundary so the function becomes characterizable in a controlled environment.

### Approach

A new **MockAdapter** abstraction. Users declare adapters in a YAML or Python file:

```yaml
# pinion.mocks.yaml
adapters:
  - target: requests.get
    strategy: replay
    fixtures_dir: ./pinion_fixtures/http_get/
  - target: psycopg2.connect
    strategy: stub
    return_value:
      __class__: psycopg2.extensions.connection
      cursor: { fetchall: [] }
  - target: pathlib.Path.read_text
    strategy: route
    routes:
      "config/*.yaml": "./pinion_fixtures/config_yaml.txt"
      default: ""
```

The sandbox driver loads the adapter file, monkey-patches the named targets in the subprocess at import time (similar to the existing `mock_io=True` socket blocker), and records each call so the emitter can replay them deterministically in pytest.

### Strategies (v2.2 scope)

- `replay` — record live call/response pairs in a recording session, then replay in tests (VCR-style)
- `stub` — return a fixed value
- `route` — match call argument to a routing table, return per-route value

### Refusal & safety

- The `replay` recording mode runs the function **with real IO** at the user's explicit opt-in (`pinion record`), under a separate command from `characterize`. The two modes are not interleaved.
- Adapter files are checksummed; the emitted test embeds the SHA so regenerating tests against a different adapter set is detected.
- Adapters are scoped per-function-under-test; no global monkey-patching across the entire test suite.

### DoD

- [ ] `pinion record --function foo --adapters pinion.mocks.yaml` records traffic
- [ ] `pinion characterize` consumes the adapter file
- [ ] Emitted pytest uses `unittest.mock.patch` decorators reflecting the adapter set
- [ ] Demo: characterize `requests.get`-using function against pre-recorded HTTP fixture

---

## v2.3 — Golden-master diff mode

### Problem

The most concrete payoff of characterization tests is the ability to run them against a refactor candidate and see whether anything changed. v1 emits tests once; v2.3 runs them as a diff.

### Approach

New CLI command:

```bash
pinion diff legacy/order_service.py --against refactor/order_service.py \
    --function calculate_total --max-cases 12
```

1. Profile and synthesize against the **original** file (using v1 pipeline).
2. Run the captured input cases against the **candidate** file in the sandbox.
3. Compare each capture pair (return value, exception, stdout, sandbox violations).
4. Emit a structured diff report (Markdown + machine-readable JSON):

```
slugify
├── 8 cases, 0 changed, 100% agreement ✓
├── line coverage on candidate: 91%, branches: 87%
└── no behavioural drift detected.

calculate_total
├── 12 cases, 2 changed:
│   ├── normal_high_value_gold: return 700.0 → 700 (type changed: float → int)
│   └── boundary_zero_price: TypeError → ZeroDivisionError (different exception)
└── REVIEW REQUIRED.
```

### New / modified models

```python
class BehaviourDiff(BaseModel):
    input_case_id: str
    original: BehaviorCapture
    candidate: BehaviorCapture
    changed: bool
    change_summary: str            # human description
    severity: Literal["none", "type-only", "value", "exception", "fatal"]

class DiffReport(BaseModel):
    function_name: str
    original_path: str
    candidate_path: str
    cases_compared: int
    cases_changed: int
    diffs: list[BehaviourDiff]
    candidate_coverage: CoverageReport
    overall_verdict: Literal["clean", "review", "drifted"]
```

### MCP tool

`diff_function(original_path, candidate_path, function_name, ...)` returns the `DiffReport` JSON.

### DoD

- [ ] Diff against an introduced regression (manually broken refactor) flags it
- [ ] Diff against a behaviour-preserving refactor (rename, formatting) reports `clean`
- [ ] CI integration recipe: `pinion diff` exit code maps to `clean=0`, `review=1`, `drifted=2`
- [ ] HTML rendering of `DiffReport` for human consumption

---

## v2.4 — Source-hash caching

### Problem

Re-running `pinion characterize` on an unchanged file currently re-spends LLM tokens and time. With wider adoption (whole-module characterization, CI integration) this becomes wasteful.

### Approach

Persist `(source_hash, max_cases, threshold) -> CharacterizationResult` in a local SQLite cache (`~/.pinion/cache.db` or project-local `.pinion/cache.db`).

Cache key components:
- `source_hash` (SHA-256 of function source — already in v1 `FunctionProfile`)
- Synthesis parameters: `max_cases`, `coverage_threshold`, `max_rounds`, `temperature`, `model`
- Pinion version (cache invalidates on Pinion upgrade)

Cache miss → full pipeline. Cache hit → return stored result and re-emit pytest with current path.

### CLI flags

- `--no-cache` (force re-synthesis)
- `--cache-dir PATH` (override default location)
- `pinion cache list|stats|clear` subcommands

### MCP tool

`health_check` gains `cache_stats` field.

### Privacy / security note

Cache stores LLM inputs/outputs as plain JSON. Users in regulated environments may prefer to disable caching; document the data residency boundary clearly.

### DoD

- [ ] Cache hit/miss observable from `--verbose` output
- [ ] Hit rate > 90% on a 5-function module across two consecutive runs
- [ ] Cache size auto-bounded (LRU, default 100 MB)

---

## v3 (looking further)

These are firmer than "ideas" but less than "next-up":

### v3.0 — TypeScript via tree-sitter

- Switch the analyzer's AST extraction to tree-sitter for both Python and TypeScript
- TypeScript synthesis uses `vitest` as the emitter target
- Sandbox uses Node `vm` module + `worker_threads` for isolation
- Provider abstraction unchanged (LLM is language-agnostic)
- Demo on a real legacy TypeScript module (`lodash`-style utilities)

### v3.1 — Java + JUnit emitter

- Tree-sitter for Java is mature
- Sandbox uses JVM with security manager (deprecated in JDK 17+, alternative TBD — likely subprocess + classpath isolation)
- Major decision point: do we synthesize JUnit 4 / 5 / TestNG? → v3.1 picks JUnit 5 by default with `--framework` override

### v3.2 — Property-based test synthesis (Hypothesis strategies)

Move beyond input examples to **input strategies**. The LLM produces Hypothesis `@given` strategies based on the function profile, and Pinion runs Hypothesis with the strategies to find shrunk failing cases. Output is a hybrid pytest file: pinned cases (v1 style) plus property tests (new).

This is the most research-heavy item — it competes with EvoSuite/Hypothesis itself, so the bar for differentiation is high. Likely needs a paper-grade evaluation before committing.

### v3.3 — VS Code extension

- Right-click on a function → "Pin behaviour with Pinion"
- Inline coverage decorations on the source file
- One-click diff after refactor (uses v2.3 underneath)
- Multi-LLM provider switcher in the status bar

### v3.4 — Web playground

A static site (single-binary serverless) that runs Pinion-in-browser via Pyodide for offline demos. Useful for documentation and onboarding; not for production use (no real sandbox).

---

## Sequencing & dependencies

```
v2.0 class methods ──┐
                     ├─→ v2.3 diff mode (needs method support for full value)
v2.1 async ──────────┘
                     ├─→ v2.4 cache (after v2.0/2.1 stabilize, since cache key includes class context)
v2.2 mock adapters ──┘

v3.0 TypeScript ── independent (parallel team if available)
v3.1 Java ─────── independent (parallel team if available)
v3.2 property ─── after v2.4 (cache helps with PBT cost)
v3.3 IDE ──────── after v2.3 (diff is the killer feature for IDE workflow)
v3.4 playground ─ low priority, anytime
```

Suggested release cadence: v2.0–v2.4 over ~6 months post-v1, v3.x as opportunities allow.

---

## Open design questions (need user / community input)

1. **Class method `setup` complexity ceiling.** Should we cap `post_init_calls` at N steps to avoid the LLM building elaborate state machines that humans can't review? Current proposal: cap at 5, configurable.
2. **Cache invalidation strategy.** Per-Pinion-minor-version (current proposal) vs. per-emitter-template-version vs. content-addressed only?
3. **Diff severity ranking.** Should `type-only` (e.g. int → float for numerically equal value) be flagged as `review` or `clean` by default? Likely a per-team preference; expose via `--severity-policy` config.
4. **Mock adapter file format.** YAML (proposed) vs. Python DSL vs. JSON Schema. YAML is most readable but loses Python-native types; Python DSL is most expressive but harder to validate.
5. **Async + sync mixed modules.** When `characterize_module` hits a mix, do we generate two pytest files or one with mixed markers? Leaning toward one file with `@pytest.mark.asyncio` per test; needs validation against pytest-asyncio's collection rules.

These will be resolved during the v2.0 design phase via RFC-style proposals once the v1 user base is large enough to provide signal.

---

## Builder Notes (v2.0 implementation, 2026-05-04)

These document how the v2.0 implementation made design choices
within the latitude this roadmap left open. They do not change the
contract; they record what shipped.

1. **`profile_method` strips the `self` / `cls` slot from `args` and
   `type_hints`.** The roadmap shows the LLM receives only the method's
   user-visible parameters, which is what synthesis needs to fill `args`
   / `kwargs`. The original arg position (with `self` / `cls`) is not
   retained on the FunctionProfile because the sandbox driver invokes
   the method via `getattr(instance, method)(...)` so the receiver is
   already bound.

2. **`post_init_calls` capped at 5 via Pydantic `max_length`.** Resolves
   open-question #1 with the proposed default. The synthesizer drops
   any case whose `post_init_calls` exceeds the cap; the LLM is
   reminded of the cap in `synth_input.method.md`. `--max-post-init`
   knob is **not** exposed on CLI in v2.0 (deferred until users show
   they need it).

3. **`allow_stateful` defaults to False; gate uses an AST scan of
   `self.<attr> = ...` and `self.<attr> += ...`.** This keeps the v2.0
   guarantee that "tests run on freshly-built instances unless you
   explicitly opt in." The walker only inspects assignments to the
   first positional receiver — methods that mutate state through nested
   helpers are *not* refused (they are characterized only against the
   freshly-built instance).

4. **`measure_method` reuses the in-process coverage session.** The
   coverage gate constructs an instance per case (mirroring the
   sandbox driver's behaviour) and runs the post_init chain plus the
   target method inside `coverage.Coverage(branch=True, ...)`. This
   keeps coverage measurement deterministic and out of the LLM path.

5. **Emitter groups cases by setup-hash and emits one `@pytest.fixture`
   per unique setup.** The fixture name is `_pinion_<method>_setup_<hash10>`.
   Cases with identical constructor + post_init recipes share a fixture,
   which keeps generated tests readable when the LLM uses the same
   instance shape across many cases. Cases with diverging recipes get
   their own fixture; this is verified end-to-end against the demo
   `Cart`, `Address`, and `Subscription` classes.

6. **JSON-only IO contract preserves a real-world limitation.** Pydantic
   models with `date` / `datetime` fields cannot be constructed from
   JSON-string values directly via `Subscription(started="2026-01-01")`
   — the value reaches `__init__` as a string and pydantic v2 may or
   may not coerce. The demo run for `Subscription.is_active_at`
   captures the resulting `TypeError`, which is technically correct
   characterization (it pins the failure mode the JSON-only flow would
   produce). If users want richer types they need v2.2 mock adapters or
   a future "rich values" extension to the synth contract; in v2.0 the
   user docs will call this out.

7. **Sibling-method discovery is class-body local.** The synthesizer
   prompt receives the list of *other* public methods on the same class
   (no inheritance climb). This is conservative — inherited helpers are
   reachable but not advertised — and keeps the prompt small enough to
   not blow context budget on large class hierarchies.

8. **Tests added (30 total in v2.0):**
   - `tests/test_analyzer_class.py` (12)
   - `tests/test_synthesizer_method.py` (6)
   - `tests/test_sandbox_method.py` (5)
   - `tests/test_engine_method.py` (3)
   - `tests/test_cli_class.py` (4)
   ...plus the v1 80-test suite continues to pass unchanged (110 total).

9. **MCP `characterize_method` tool added; v1 tools untouched.** The
   integration test that previously asserted exactly three tools now
   asserts the v1 set is a subset of the registered tool names — a
   minimal change consistent with additive evolution.

---

## What this document is NOT

- **Not a commitment**: timelines are aspirational. Real sequencing depends on adoption signal and contributor bandwidth.
- **Not a feature freeze for v1**: backports may happen if they don't break the SPEC.
- **Not a marketing roadmap**: this is engineering planning. External announcements only at release time.

The v1 SPEC ([`SPEC.md`](SPEC.md)) remains the authoritative contract for what is shipping today.
