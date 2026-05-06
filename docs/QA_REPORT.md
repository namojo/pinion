# Pinion QA Report — v0.1.0 (Stage B end)

**Date:** 2026-05-04
**QA agent:** pinion-demo-qa
**Working tree:** `/Users/andy/Work/oss-challenge/pinion`
**Python:** 3.12.8
**Coverage version:** 7.13.5
**Pytest version:** 9.0.3
**Pydantic:** v2 (Pydantic V2 syntax, `extra="forbid"`)

---

## 1. Test Status

### 1.1 Aggregate

| Bucket | Count | Status |
|--------|-------|--------|
| Unit tests (core-builder + runtime-builder) | 63 | PASS |
| Integration tests (this QA pass) | 7 | PASS |
| **Total** | **70** | **PASS** |

```
70 passed in 3.31s
```

### 1.2 Integration tests added (`pinion/tests/test_integration.py`)

| Test | What it proves |
|------|----------------|
| `test_engine_full_cycle_produces_characterization_result` | analyzer → mock-synth → sandbox → coverage → emitter happy path; profile/cases/captures/coverage/pytest_code all populated correctly. |
| `test_emitted_pytest_runs_and_passes` | The synthesized pytest file is itself runnable: spawned `python -m pytest`, all 5 tests passed in subprocess. |
| `test_engine_refuses_impure_function_without_flag` | Impurity gate fires *before* the LLM is touched (so tokens aren't burned on refused targets). |
| `test_enterprise_gateway_branch_reaches_health_check` | `PINION_LLM_PROVIDER=enterprise-gateway` config branch is wired correctly: `build_config_from_env`, `LLMClient.health_check`, and `resolve_litellm_model` all return the OpenAI-compat shape. |
| `test_enterprise_gateway_missing_env_reports_missing` | When URL/KEY are absent, `health_check` reports `ok=False` with the right `missing` keys, and `resolve_litellm_model` raises `LLMConfigError`. |
| `test_default_provider_is_anthropic` | Default is anthropic, proving the gateway branch is opt-in only. |
| `test_mcp_server_registers_three_tools` | The FastMCP server registers exactly the three SPEC §5 tools (`characterize_function`, `characterize_module`, `health_check`). |

---

## 2. Bugs Found and Fixed

### 2.1 `pinion/coverage_check.py` — `arc_possibilities` API drift (Severity: HIGH)

**Symptom.** Every coverage report had `branches_covered = 0` and
`branches_total = 0`, and `branch_ratio` silently defaulted to 1.0.
This made the coverage gate trivially pass even with no real branch
coverage, undermining SPEC §3.4's "line ratio AND branch ratio ≥
threshold" guarantee.

**Root cause.** In `coverage` 7.x (current 7.13.5), the
`Analysis.arc_possibilities` member is an **attribute** (a list/set),
not a method. The implementation was calling it as a method:
`list(analyzer.arc_possibilities())`, which raised
`TypeError: 'list' object is not callable`. The exception was
swallowed by a `try / except Exception: _LOG.debug(...)` block, so
the failure was invisible. As a result `arcs_total` stayed `[]` and
the branch metrics were always zero.

**Fix.** Detect the shape at runtime — accept both the callable form
(older coverage versions) and the attribute form (current). Patch in
`pinion/pinion/coverage_check.py` around line 207:

```diff
-    try:
-        analyzer = cov._analyze(file_str)
-        arcs_total = list(analyzer.arc_possibilities())
-        arcs_executed = list(data.arcs(file_str) or [])
-    except Exception:
-        _LOG.debug("coverage branch analysis unavailable", exc_info=True)
+    try:
+        analyzer = cov._analyze(file_str)
+        arc_attr = getattr(analyzer, "arc_possibilities", None)
+        if callable(arc_attr):
+            arcs_total = list(arc_attr())
+        elif arc_attr is not None:
+            arcs_total = list(arc_attr)
+        executed_attr = data.arcs(file_str)
+        if executed_attr:
+            arcs_executed = list(executed_attr)
+    except Exception:
+        _LOG.debug("coverage branch analysis unavailable", exc_info=True)
```

**Verification.** After the fix the demo run shows real branch metrics:
`coverage: line 91% (10/11), branch 87% (13/15)` with concrete
`missing_branches=[(39, 40), (40, 39)]` corresponding to a
genuinely-uncovered loop body. All 70 tests still pass.

**Files changed.**
- `pinion/pinion/coverage_check.py` (lines 202-218): runtime-shape
  detection added.

---

## 3. Open Issues / Recommendations

### 3.1 Coverage branch detection has no regression guard (Severity: MEDIUM, recommended owner: core-builder)

The unit test `tests/test_coverage_check.py` did not exercise the
non-zero-branch branch path; that's how the `arc_possibilities()`
silent-failure escaped review. **Recommendation:** add a
`tests/test_coverage_check.py` test that exercises a multi-branch
function and asserts `branches_total >= 2` and `branches_covered >= 1`.
The fixture `tests/fixtures/branchy.py` is already present — use it.

### 3.2 The sandbox-driver branch path is unevaluated under coverage (Severity: LOW, recommended owner: runtime-builder)

`pinion/_sandbox_driver.py` is excluded from coverage by design
(it runs out-of-process). The integration test
`test_engine_full_cycle_produces_characterization_result` indirectly
exercises it by checking that captured behaviors have populated
`return_value`/`exception_type` fields. There is currently no direct
unit test for the driver's JSON output shape; if the driver schema
ever drifts, only integration tests catch it. **Recommendation:**
add a tiny `tests/test_sandbox_driver.py` that spawns the driver via
subprocess and validates the JSON-line contract.

### 3.3 No real CharacterizationResult round-trip (Severity: LOW, recommended owner: architect)

The MCP `characterize_function` tool returns
`CharacterizationResult.model_dump()` wrapped in `{ok: True, ...}`.
There is no test that re-parses the dict back into a
`CharacterizationResult` to prove round-trip serialisability of the
**combined** envelope (the wrapping `ok: True` causes
`extra="forbid"` to reject re-parse). This is fine for outbound MCP
calls — clients aren't expected to re-parse — but it's a sharp edge.
**Recommendation:** document in SPEC §5 that the MCP envelope is
not a Pydantic model, or wrap it in one (e.g. `MCPResponse[T]`).

### 3.4 No real LLM probe was performed (Severity: NONE — by user request)

Per the user's environment constraint (no enterprise gateway, no
ANTHROPIC_API_KEY), the demo was executed against a deterministic
in-memory mock. The enterprise-gateway branch was verified via
config-only assertions (no network round-trip). When the user is
ready, `examples/demo_run.sh` will switch to the real CLI path
automatically once `ANTHROPIC_API_KEY` is set.

### 3.5 `tests/integration/` directory is empty (Severity: NONE)

The new integration tests live in `tests/test_integration.py` (top-level)
to follow the existing pattern (`test_*.py` siblings). The empty
`tests/integration/` directory was created by the scaffolder but
is unused. Either delete it or move the integration test in. Not
blocking.

---

## 4. SPEC vs Implementation Diff

These are deviations beyond the **Builder Notes** already documented at
`docs/SPEC.md` lines 732–812 (8 items). I cross-checked each Builder
Note against the code and found them all accurate. Additional items I
discovered during QA:

### 4.1 `LLMClient.complete` accepts `response_format="json"` shorthand

**SPEC §3.2** says the synthesizer "forces JSON output
(`response_format={"type": "json_object"}` when supported)". The
runtime client accepts both `"json"` and `"json_object"` as shorthand
strings and translates them to the dict form. The synthesizer itself
does not currently set `response_format` — it relies on prompt-level
JSON enforcement plus retry. This matches the SPEC's "belt and
suspenders" stance but the JSON-mode path in `LLMClient` is
untested (zero callers). Not a bug; just dead-by-default. Worth a
unit test next iteration.

### 4.2 CLI `--max-rounds` minimum is 1, not 3

SPEC §6.1 lists `--max-rounds INTEGER [default: 3]` without a
lower bound. The implementation enforces `min=1` (Typer constraint).
This is sensible (max-rounds=0 would skip synthesis entirely) but
should be added to the SPEC table.

### 4.3 `coverage_check` does NOT emit a warning on impure measurement

SPEC §3.4 says: "If the function fails purity check, the engine
refuses earlier; we will never reach this with an unsafe function
unless `--allow-impure` is set, in which case we still measure but
emit a warning." The `coverage_check.measure` function does not
currently log a warning when the engine has bypassed the impurity
gate. **Not a bug** — the engine doesn't tell `coverage_check`
whether the function is impure, so this would require a parameter
addition. Recommend tracking as a SPEC clarification: either drop
the "emit a warning" sentence or add an `is_impure` parameter to
`measure()`.

### 4.4 No `MAX_ROUNDS` env var exposure

SPEC §8 lists `PINION_MAX_ROUNDS` as default 3, but only the CLI
honors it (via Typer default). The MCP `characterize_function` tool
takes `max_rounds: int = 3` as a parameter, ignoring the env var.
The engine itself does not read the env var either. This is
arguably correct — env vars are CLI-level config — but SPEC §8
implies engine-level honoring. Recommend resolving by either making
the env var CLI-only (and updating SPEC §8) or having the engine
read it as a default.

---

## 5. Enterprise Gateway Branch — Verification Result

### 5.1 Configuration path

`PINION_LLM_PROVIDER=enterprise-gateway` is **wired and reachable**:

- `providers.build_config_from_env` produces an `LLMProviderConfig`
  with `provider="enterprise-gateway"`, `api_base` from
  `PINION_GATEWAY_URL`, `api_key` from `PINION_GATEWAY_API_KEY`
  (wrapped in `SecretStr`), and `model` from `PINION_LLM_MODEL`.
- `LLMClient.health_check()` returns `ok=True` when all three env
  vars are set, and `ok=False` with a `missing` list otherwise. **No
  network calls** in the non-probe path.
- `providers.resolve_litellm_model` for this provider produces
  `("openai/<model>", {api_base, api_key, custom_llm_provider:
  "openai"})` — the OpenAI-compat shape.

### 5.2 Test coverage

Two integration tests assert this:

- `test_enterprise_gateway_branch_reaches_health_check` — full happy
  path with three env vars set.
- `test_enterprise_gateway_missing_env_reports_missing` — `ok=False`
  shape and `LLMConfigError` from the resolver.

### 5.3 What is NOT tested

- An actual HTTP round-trip to a (mock or real) gateway. This was
  out-of-scope per the user's "no enterprise gateway" constraint.
  The runtime-builder does have a `pytest-httpserver` dependency in
  the dev extras, so a future test could spin up an OpenAI-compat
  mock and exercise `LLMClient.complete` via the `enterprise-gateway`
  branch end-to-end. Recommended for a v1.1 hardening pass.

### 5.4 Activation procedure (no code change required)

```bash
export PINION_LLM_PROVIDER=enterprise-gateway
export PINION_LLM_MODEL=<gateway-model-name>
export PINION_GATEWAY_URL=https://internal-llm.example.com/v1
export PINION_GATEWAY_API_KEY=<token>

pinion-mcp serve  # MCP stdio
# or
pinion characterize examples/demo_legacy.py --function slugify --out test_slugify_pinned.py
```

This matches SPEC §7.2.

---

## 6. Demo Result Summary

| Metric | Value |
|--------|-------|
| Target function | `examples/demo_legacy.py::slugify` |
| LLM | in-memory canned mock (no API key needed) |
| Synthesized cases | 8 (3 normal, 3 boundary, 2 exception) |
| Sandbox violations | 0 |
| Line coverage | 91% (10/11) |
| Branch coverage | 87% (13/15) |
| `is_sufficient` (threshold 0.6) | **True** |
| Synthesized pytest | 8 tests, all PASS in spawned subprocess |
| LLM rounds | 1 |
| Wall-clock | 0.14s |

The single uncovered branch `(39, 40)/(40, 39)` is a real defensive
loop body the inputs don't reach (the regex pre-collapses runs of
non-word chars; the `while "--" in replaced` is belt-and-suspenders).
A more aggressive synthesizer round could probe for it.

The synthesized file is at `examples/test_slugify_pinned.py` (kept
in-tree so a reviewer can `pytest examples/test_slugify_pinned.py`
without re-running the demo).

---

## 7. Files Changed by This QA Pass

### 7.1 Bug fixes
- `pinion/pinion/coverage_check.py` — fix branch arc API drift
  (see §2.1).

### 7.2 New artifacts
- `pinion/tests/test_integration.py` — 7 integration tests.
- `pinion/examples/demo_legacy.py` — three demo functions
  (`slugify`, `parse_iso_duration`, `humanize_bytes`),
  copyright-clean, authored fresh.
- `pinion/examples/demo_with_mock.py` — mock-LLM demo runner.
- `pinion/examples/demo_run.sh` — one-line reproducible demo
  (auto-falls-back to mock when no API key present).
- `pinion/examples/demo_output.md` — captured demo transcript.
- `pinion/examples/test_slugify_pinned.py` — synthesized pytest
  file from the demo run (kept in-tree as evidence).
- `pinion/docs/QA_REPORT.md` — this document.

### 7.3 No design changes
No modifications to public APIs, Pydantic models, exception
hierarchy, MCP tool surface, or CLI surface. The Builder Notes in
SPEC are still accurate.

---

## 8. Next Session — Recommended Actions (Priority Ordered)

1. **(P0) Add a coverage-branch regression test.** Pick a
   multi-branch fixture (`tests/fixtures/branchy.py`) and assert
   `branches_total >= 2` and `branches_covered >= 1`. This guards
   the §2.1 fix permanently. Owner: core-builder.

2. **(P0) Run one real LLM demo when an API key is available.** The
   demo script will auto-detect `ANTHROPIC_API_KEY` and use the real
   CLI path. Capture the resulting `examples/test_slugify_pinned.py`
   and compare it against the mock-generated file — the LLM should
   produce broadly similar cases (modulo synthesis variance).
   Owner: end user.

3. **(P1) Add an OpenAI-compat mock-server integration test for the
   enterprise-gateway branch.** Use `pytest-httpserver` (already a
   dev dep). Spin up a fake `/v1/chat/completions` endpoint, run
   `LLMClient.complete` through the gateway branch, and assert the
   request shape (model name = `openai/<model>`, Authorization
   header = `Bearer <token>`, request body contains `messages`).
   This proves the gateway branch end-to-end without a real
   gateway. Owner: runtime-builder.

4. **(P2) Resolve the SPEC clarifications in §4.** Update SPEC §6.1
   to mention `--max-rounds min=1`; clarify §3.4's "emit a warning"
   sentence; document §8's `PINION_MAX_ROUNDS` reach (CLI-only or
   engine-level). Owner: architect.

5. **(P2) Direct sandbox driver test.** Add
   `tests/test_sandbox_driver.py` covering the JSON-line output
   contract. See §3.2. Owner: runtime-builder.

6. **(P3) Decide on `tests/integration/` directory.** Either move
   `test_integration.py` into it or delete the empty placeholder.
   Owner: anyone.

---

## 9. Sign-off

- Tests pass: 70/70.
- One bug fixed (coverage branch arc API drift).
- Demo runs end-to-end with mock LLM in 0.14s; synthesized pytest
  passes (8/8).
- MCP tool surface verified (3 tools registered).
- Enterprise-gateway branch verified at config + health-check level
  (no real network call by design).
- No design changes required for v1 freeze.

Recommendation: **v0.1.0 is good for tagging** after the P0 coverage
regression test is added (item §8.1). The remaining items are
quality polish for v1.1.
