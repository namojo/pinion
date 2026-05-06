# Pinion — Detailed Design Specification (SPEC.md)

**Project:** Pinion — AI-Powered Characterization Test Generator MCP
**Version:** 0.1.0 (MVP / v1)
**Status:** Frozen design contract for implementation
**Author:** pinion-architect
**Date:** 2026-05-04
**License:** Apache License 2.0

> This document is the single source of truth for v1. Builders (`core-builder`, `runtime-builder`, `demo-qa`) MUST follow it 100%. If a contradiction with code is found, fix the code or escalate; do not silently diverge.

---

## 1. Goals & Non-Goals

### 1.1 Goal (one paragraph)

Generate trustworthy regression (characterization) tests for legacy Python code that lacks tests. The tool reads a target function, deterministically extracts a structural profile, asks an LLM to synthesize representative inputs (normal / boundary / exception), executes those inputs in a sandbox to capture observed behavior, validates coverage, and emits a standard `pytest` file. The resulting tests pin existing behavior so a developer can refactor safely. Pinion is exposed both as a CLI and as an MCP (Model Context Protocol) stdio server so it works inside Claude Code, Codex CLI, Gemini CLI, and `revfactory/harness` without modification.

### 1.2 In-scope (v1)

- **Language:** Python 3.11+ source code.
- **Target:** A single **pure function** (top-level `def` or `async def` that does not use I/O / network / DB / global state) defined at module top-level.
- **Output:** A single self-contained `pytest` file pinning observed behavior.
- **Coverage gate:** `coverage.py` line + branch measurement with self-correcting LLM re-synthesis (max 3 rounds).
- **LLM providers:** `anthropic`, `openai`, `gemini`, `ollama`, `enterprise-gateway` (via LiteLLM). The enterprise-gateway slot is **wired but inactive by default** (see §7).
- **Surfaces:** CLI (`pinion`, `pinion-mcp`) and MCP stdio server with 3 tools (see §5).
- **Sandbox:** subprocess + `resource.setrlimit` + env whitelist + working-directory isolation + best-effort socket disable. macOS + Linux only.
- **License:** Apache 2.0.

### 1.3 Out-of-scope (v1, reserved for v2/v3)

- Class methods, instance state, `self` injection, async I/O integration, generators, decorators that require runtime context.
- Side-effect-heavy I/O functions (file write, DB, network, subprocess). v1 will detect and **refuse** these unless `--allow-impure` is explicitly set, and even then will not auto-mock — it will mark cases as "captured under best-effort sandbox" without correctness guarantees.
- Multiple languages (Java/TypeScript). The AST abstraction layer is built on `ast` only; tree-sitter is **not** a v1 dependency (we declare the abstraction boundary but do not include tree-sitter to keep MVP lean).
- True OS-level isolation (containers, seccomp). v1 uses process-level isolation; users should run on disposable workstations or CI runners.
- Property-based test generation (Hypothesis-style strategy inference). v1 emits concrete pinned cases only.
- Golden-master diff mode (planned v2).
- Windows support (best-effort only; CI tests Linux + macOS).

### 1.4 Definitions

- **Characterization test:** A test that locks in *current* observed behavior, regardless of whether that behavior is "correct." See Michael Feathers, *Working Effectively with Legacy Code*.
- **Pure-candidate function:** A function whose AST does not contain calls to a configurable list of impure module names (`os`, `sys`, `socket`, `requests`, `urllib`, `subprocess`, `open`, `pathlib.Path.open`, `sqlite3`, etc.) and does not assign to module-level globals or `nonlocal` non-local names. v1 refuses non-pure candidates by default.
- **Cycle:** One end-to-end run for one function.
- **Round:** One LLM input-synthesis attempt within a cycle. A cycle has up to `MAX_ROUNDS` rounds (default 3).

---

## 2. Architecture

### 2.1 Component diagram (textual)

```
                                +----------------------+
                                |        CLI           |
                                | (pinion characterize)|
                                +----------+-----------+
                                           |
                                           v
+------------------+        +---------------------------------+        +-----------------+
|   MCP Server     | -----> |      Pinion Engine (pure)       | <----- |   LLM Provider  |
| (FastMCP stdio)  |        |   orchestrates 1 cycle          |        |  (LiteLLM)      |
| pinion-mcp serve |        |                                 |        |  anthropic/     |
+------------------+        |  +--------------------------+   |        |  openai/        |
                            |  | analyzer.py              |   |        |  ollama/        |
                            |  | - profile_function()     |   |        |  enterprise-    |
                            |  +--------------------------+   |        |  gateway        |
                            |  | synthesizer.py           |   |        +-----------------+
                            |  | - synthesize_inputs()    |   |
                            |  +--------------------------+   |        +-----------------+
                            |  | sandbox.py               |   | -----> | subprocess      |
                            |  | - execute()              |   |        | + rlimit        |
                            |  +--------------------------+   |        | + env whitelist |
                            |  | coverage_check.py        |   |        +-----------------+
                            |  | - measure()              |   |
                            |  +--------------------------+   |
                            |  | emitter.py               |   |
                            |  | - emit_pytest()          |   |
                            |  +--------------------------+   |
                            |                                 |
                            +---------------------------------+
                                           ^
                                           |
                                  +--------+--------+
                                  |   models.py      |
                                  | (Pydantic V2)    |
                                  +-----------------+
```

### 2.2 Data flow — one cycle

```
file_path, function_name, max_cases, coverage_threshold
        |
        v
[1] analyzer.profile_function(file_path, function_name)
        -> FunctionProfile (signature, AST, branch_count, externals, source_hash)
        |
        v
[2] synthesizer.synthesize_inputs(profile, max_cases, missing_branches=[], previous_attempts=[])
        -> list[InputCase] (round 1)
        |
        v
[3] sandbox.execute(file_path, function_name, list[InputCase])
        -> list[BehaviorCapture] (one per InputCase)
        |
        v
[4] coverage_check.measure(file_path, function_name, list[InputCase])
        -> CoverageReport
        |
        +--- is_sufficient? ---YES---> [6]
        |                       NO
        |                        |
        v                        v
[5]  rounds < MAX_ROUNDS ?  YES -> back to [2] with missing_branches + previous_attempts
                            NO  -> proceed to [6] with current best
        |
        v
[6] emitter.emit_pytest(profile, captures, coverage)
        -> str (pytest source code)
        |
        v
[7] write to output_path (if provided), return CharacterizationResult
```

### 2.3 Determinism boundary

- **Deterministic** (no LLM): `analyzer`, `sandbox`, `coverage_check`, `emitter`. Must produce byte-identical output for identical input.
- **LLM-dependent**: `synthesizer` only. Wrapped behind a strict JSON-only contract; outputs are validated against `InputCase` Pydantic schema before being trusted.
- **Engine** (`engine.py`) glues them. It is deterministic except where it calls `synthesizer`.

---

## 3. Modules & Public API

All modules live under `pinion/pinion/`. Public APIs are stable for v1; private helpers are prefixed `_`.

### 3.1 `pinion.analyzer`

```python
def profile_function(file_path: str, function_name: str) -> FunctionProfile: ...
```

- Parses the file with `ast.parse`.
- Locates a top-level `FunctionDef` or `AsyncFunctionDef` matching `function_name`.
- Extracts signature, type hints (as strings), docstring, source code (via `ast.get_source_segment`), branch count (count of `If`, `For`, `While`, `Try`, `With`, `BoolOp`, `IfExp`, `Match` nodes within the function body), and external calls (a flat list of dotted names called inside the body, e.g. `os.path.join`, `requests.get`).
- Computes `is_pure_candidate`: True iff none of the externals match the configured impure-prefix set (`os`, `sys`, `socket`, `requests`, `urllib`, `httpx`, `subprocess`, `open`, `sqlite3`, `psycopg2`, `pymysql`, `redis`, `pathlib`).
- Computes `source_hash`: SHA-256 of the function source (used by the cache, future v2).
- Raises `AnalyzerError` on parse failure or if the function is not found.

### 3.2 `pinion.synthesizer`

```python
def synthesize_inputs(
    profile: FunctionProfile,
    max_cases: int,
    missing_branches: list[tuple[int, int]] | None = None,
    previous_attempts: list[InputCase] | None = None,
    config: LLMProviderConfig | None = None,
) -> list[InputCase]: ...
```

- Loads the prompt template at `pinion/pinion/prompts/synth_input.md`.
- Substitutes placeholders (see §8 of the prompt template) with `profile` fields.
- Calls LiteLLM via `litellm.completion(...)`. Resolves provider/model/api_base from `LLMProviderConfig` (built from env vars by default — see §8).
- Forces JSON output (`response_format={"type": "json_object"}` when supported, otherwise prompt-level enforcement plus `json.loads` validation).
- Validates each item against the `InputCase` schema. Drops invalid items and raises `SynthesisError` if zero valid items remain.
- Returns at most `max_cases` items.

### 3.3 `pinion.sandbox`

```python
def execute(
    file_path: str,
    function_name: str,
    cases: list[InputCase],
    timeout_seconds: float = 5.0,
    memory_mb: int = 256,
) -> list[BehaviorCapture]: ...
```

- For each case, spawns a fresh `subprocess.Popen` running a small driver script (`pinion._sandbox_driver`) that:
  1. Applies `resource.setrlimit(RLIMIT_CPU, ...)`, `RLIMIT_AS`, `RLIMIT_NOFILE` on Linux/macOS.
  2. Replaces `os.environ` with a whitelist (`PATH`, `PYTHONPATH`, `LANG`, `LC_ALL`, `HOME`, `TMPDIR`).
  3. Replaces `socket.socket` with a stub that raises `OSError("network disabled")`.
  4. Imports the target module by file path, calls the function with `*args, **kwargs`.
  5. Writes a JSON-line capture to stdout: `{returncode, return_value_repr, exception_type, exception_repr, stdout_tail, stderr_tail, elapsed_seconds, sandbox_violations}`.
- Honors `timeout_seconds`. On timeout, kills the process and records `SandboxTimeout`.
- Never lets a sandbox failure for one case crash the engine — each case yields a `BehaviorCapture` (possibly with failure metadata).

### 3.4 `pinion.coverage_check`

```python
def measure(
    file_path: str,
    function_name: str,
    cases: list[InputCase],
    threshold: float = 0.8,
) -> CoverageReport: ...
```

- Uses `coverage.Coverage(branch=True, include=[file_path])` to drive the function over all `cases`.
- Runs in-process (not in sandbox) because we trust pure-candidate functions inside a measurement context. (If the function fails purity check, the engine refuses earlier; we will never reach this with an unsafe function unless `--allow-impure` is set, in which case we still measure but emit a warning.)
- Reports `lines_covered`, `lines_total`, `branches_covered`, `branches_total`, `missing_lines`, `missing_branches`, and `is_sufficient = (line_ratio >= threshold AND branch_ratio >= threshold)`.

### 3.5 `pinion.emitter`

```python
def emit_pytest(
    profile: FunctionProfile,
    cases: list[InputCase],
    captures: list[BehaviorCapture],
    coverage: CoverageReport,
    module_import_path: str | None = None,
) -> str: ...
```

- Produces a single `pytest` file as a string.
- Layout:
  - Header comment naming Pinion, version, generation timestamp, source hash, coverage summary.
  - One import line for the function under test (computed from `profile.file_path`).
  - One `pytest.mark.parametrize`-style block per `InputCase` with `id=` matching `InputCase.id`.
  - For each case: `assert_*` form depends on whether the capture has an exception or a value:
    - Value case: `assert function(*args, **kwargs) == EXPECTED_REPR_LITERAL`. If repr can't be eval'd, fall back to `repr(actual) == EXPECTED_REPR_STR`.
    - Exception case: `with pytest.raises(EXPECTED_TYPE): function(*args, **kwargs)`.
  - Footer comment listing missing lines / branches if any.
- Pure function. No file I/O.

### 3.6 `pinion.engine`

```python
def characterize(
    file_path: str,
    function_name: str,
    max_cases: int = 10,
    coverage_threshold: float = 0.8,
    max_rounds: int = 3,
    allow_impure: bool = False,
    output_path: str | None = None,
    config: LLMProviderConfig | None = None,
) -> CharacterizationResult: ...
```

- Orchestrates one cycle as described in §2.2.
- If `output_path` is provided, writes the emitted pytest file there (creating parent dirs) and stamps `output_path` into the result.
- Returns a fully-populated `CharacterizationResult`.
- Raises domain exceptions (§9) on unrecoverable failures; otherwise always returns a result, even if coverage is below threshold (with `coverage.is_sufficient = False`). The decision to fail-the-build belongs to the caller.

### 3.7 `pinion.providers`

```python
def build_config_from_env() -> LLMProviderConfig: ...
def resolve_litellm_model(config: LLMProviderConfig) -> tuple[str, dict]: ...
    # returns (model_string_for_litellm, extra_kwargs e.g. {"api_base": "..."})
```

See §7.

### 3.8 `pinion.cli`

```python
app: typer.Typer  # exposes `pinion characterize ...`
def mcp_serve_entry() -> None: ...  # entry point for `pinion-mcp serve`
```

### 3.9 `pinion.mcp_server`

```python
def serve_stdio() -> None: ...  # FastMCP stdio entry; registers 3 tools (§5)
```

---

## 4. Pydantic Models (`pinion.models`)

Pydantic V2 syntax. All models inherit `pydantic.BaseModel`. Unknown fields are forbidden (`model_config = ConfigDict(extra="forbid")`). All fields documented inline.

### 4.1 `ArgSpec`

| Field | Type | Default | Description |
|---|---|---|---|
| `name` | `str` | required | Parameter name. |
| `annotation` | `str \| None` | `None` | String form of the annotation, e.g. `"int"`, `"list[str]"`. |
| `default` | `str \| None` | `None` | String repr of default value, or `None` if no default. |
| `kind` | `Literal["positional", "keyword", "var_positional", "var_keyword"]` | `"positional"` | Parameter kind. |

### 4.2 `FunctionProfile`

| Field | Type | Default | Description |
|---|---|---|---|
| `name` | `str` | required | Function name. |
| `file_path` | `str` | required | Absolute path to the source file. |
| `signature` | `str` | required | Reconstructed signature string, e.g. `"def add(a: int, b: int = 0) -> int"`. |
| `type_hints` | `dict[str, str]` | `{}` | Map of param/return name to annotation string. Return key is `"return"`. |
| `docstring` | `str \| None` | `None` | Raw docstring, may contain newlines. |
| `source` | `str` | required | Full function source as a string. |
| `args` | `list[ArgSpec]` | `[]` | Structured parameter specs. |
| `branch_count` | `int` | `0` | Count of branching AST nodes inside the function body. |
| `called_externals` | `list[str]` | `[]` | Dotted names of external calls, e.g. `["math.sqrt", "os.path.join"]`. |
| `is_pure_candidate` | `bool` | `True` | False iff any external matches the impure prefix set. |
| `source_hash` | `str` | required | Hex SHA-256 of `source`. |

### 4.3 `InputCase`

| Field | Type | Default | Description |
|---|---|---|---|
| `id` | `str` | required | Stable case ID, e.g. `"normal_basic"`, `"boundary_zero"`. ASCII, snake_case, max 60 chars. |
| `args` | `list` | `[]` | Positional arguments as a JSON-serializable list. |
| `kwargs` | `dict[str, object]` | `{}` | Keyword arguments. |
| `rationale` | `str` | required | One-sentence explanation of why this case matters. |
| `expected_category` | `Literal["normal", "boundary", "exception"]` | required | Test category hint. |

### 4.4 `BehaviorCapture`

| Field | Type | Default | Description |
|---|---|---|---|
| `input_case_id` | `str` | required | FK to `InputCase.id`. |
| `returncode` | `int` | `0` | Sandbox process exit code. `0` means clean. |
| `stdout` | `str` | `""` | Last 4KB of subprocess stdout. |
| `stderr` | `str` | `""` | Last 4KB of subprocess stderr. |
| `return_value` | `str` | `""` | `repr()` of the function return value (truncated to 4KB), empty if exception path. |
| `exception_type` | `str \| None` | `None` | Fully qualified exception class name, e.g. `"builtins.ValueError"`. |
| `exception_repr` | `str \| None` | `None` | `repr()` of the exception object. |
| `elapsed_seconds` | `float` | `0.0` | Wall-clock seconds. |
| `sandbox_violations` | `list[str]` | `[]` | Any violations detected (e.g. `"timeout"`, `"network_blocked"`, `"memory_limit"`). |

### 4.5 `CoverageReport`

| Field | Type | Default | Description |
|---|---|---|---|
| `lines_covered` | `int` | `0` | Lines of the function executed. |
| `lines_total` | `int` | `0` | Total executable lines in the function. |
| `branches_covered` | `int` | `0` | Branch arcs taken. |
| `branches_total` | `int` | `0` | Total branch arcs. |
| `missing_lines` | `list[int]` | `[]` | Line numbers not executed. |
| `missing_branches` | `list[tuple[int, int]]` | `[]` | (from_line, to_line) arcs not taken. |
| `is_sufficient` | `bool` | `False` | True iff line ratio >= threshold AND branch ratio >= threshold. |
| `threshold` | `float` | `0.8` | Threshold used for the decision. |

### 4.6 `CharacterizationResult`

| Field | Type | Default | Description |
|---|---|---|---|
| `profile` | `FunctionProfile` | required | The deterministic profile of the target function. |
| `input_cases` | `list[InputCase]` | required | Final accepted input set across all rounds. |
| `captures` | `list[BehaviorCapture]` | required | One per `input_case`. |
| `coverage` | `CoverageReport` | required | Final coverage report. |
| `pytest_code` | `str` | required | Emitted pytest source. |
| `output_path` | `str \| None` | `None` | Where the file was written, if `--out` was given. |
| `elapsed_seconds` | `float` | `0.0` | Total cycle wall-clock. |
| `llm_rounds` | `int` | `1` | Number of synthesis rounds executed. |

### 4.7 `LLMProviderConfig`

| Field | Type | Default | Description |
|---|---|---|---|
| `provider` | `Literal["anthropic", "openai", "gemini", "ollama", "enterprise-gateway"]` | `"anthropic"` | Selected provider. |
| `model` | `str` | `"claude-sonnet-4-5"` | Model name. Resolved against provider per §7. |
| `api_base` | `str \| None` | `None` | Override for OpenAI-compatible endpoints (Ollama, enterprise gateway). |
| `api_key` | `SecretStr \| None` | `None` | API key (loaded from env, never logged). |
| `max_retries` | `int` | `2` | LiteLLM retry count on transient failures. |
| `temperature` | `float` | `0.2` | Low temperature for reproducibility. |

---

## 5. MCP Tool Surface (FastMCP)

The MCP server registers exactly **three** tools. All return JSON-serializable dicts (FastMCP serializes Pydantic models automatically).

### 5.1 `characterize_function`

- **Description (for the LLM):** "Generate characterization (regression) pytest tests for a single Python pure function. Returns a CharacterizationResult including the emitted pytest code."
- **Input schema:**
  - `file_path: str` — absolute or workspace-relative path to a `.py` file.
  - `function_name: str` — top-level function name in that file.
  - `max_cases: int = 10` — maximum input cases to synthesize per round.
  - `coverage_threshold: float = 0.8` — minimum line+branch coverage to stop early.
  - `output_path: str | None = None` — if set, write the pytest file to this path.
  - `allow_impure: bool = False` — opt-in to run on functions flagged impure.
- **Output:** `CharacterizationResult` (Pydantic-serialized).
- **Errors:** Domain exceptions (§9) are converted to JSON-RPC errors with `code = -32000 - <error_code>` and `message = str(exc)`.

### 5.2 `characterize_module`

- **Description:** "Generate characterization tests for every pure top-level function in a module. Returns a list of CharacterizationResult."
- **Input schema:** Same as `characterize_function` but with no `function_name` and an optional `name_pattern: str | None = None` (substring match).
- **Output:** `list[CharacterizationResult]`.
- **Behavior:** Iterates pure-candidate top-level functions; each failure is captured per-function rather than aborting the whole call.

### 5.3 `health_check`

- **Description:** "Check Pinion configuration and LLM provider reachability. Returns `{ok, provider, model, api_base, version}`. Does not consume tokens unless `probe=true`."
- **Input schema:** `probe: bool = False`.
- **Output:** `dict`. When `probe=True`, sends a minimal LLM ping (one short message) to verify connectivity.

---

## 6. CLI Surface

All CLI is implemented with Typer.

### 6.1 `pinion characterize`

```
Usage: pinion characterize [OPTIONS] FILE

Arguments:
  FILE                 Python file to analyze.  [required]

Options:
  --function TEXT      Target function name. If omitted, runs against all
                       pure top-level functions (module mode).
  --out PATH           Output pytest file path. If omitted, prints to stdout.
  --coverage-threshold FLOAT
                       Coverage threshold (0.0-1.0).  [default: 0.8]
  --max-cases INTEGER  Max input cases per round.  [default: 10]
  --max-rounds INTEGER Max LLM synthesis rounds.  [default: 3]
  --allow-impure       Allow analysis of functions that look impure.
  --provider TEXT      Override PINION_LLM_PROVIDER.
  --model TEXT         Override PINION_LLM_MODEL.
  --json               Emit a JSON CharacterizationResult to stdout instead
                       of pytest code (machine-readable mode).
  --quiet              Suppress non-essential logging.
  --version            Show version and exit.
  --help               Show this message and exit.
```

Exit codes:
- `0` — success (coverage may still be below threshold; check `--strict-coverage` for stricter behavior, v2).
- `2` — usage error (bad arguments).
- `3` — analysis error (file not found, function not found, parse error).
- `4` — synthesis error (LLM unreachable / invalid output).
- `5` — sandbox error (all cases failed).
- `6` — emitter error.
- `7` — config/auth error (missing API key).

### 6.2 `pinion-mcp serve`

```
Usage: pinion-mcp serve [OPTIONS]

Options:
  --quiet      Suppress non-essential logging.
  --version    Show version and exit.
  --help       Show this message and exit.
```

Starts a FastMCP stdio server. Speaks JSON-RPC 2.0 over stdin/stdout. Logging goes to stderr only.

---

## 7. LLM Provider Abstraction

Pinion uses LiteLLM as the unified client. The `providers.py` module owns the mapping from `LLMProviderConfig` to LiteLLM's call signature.

### 7.1 Supported providers (v1)

| `provider` value | LiteLLM model string | Required env | Active in v1? |
|---|---|---|---|
| `anthropic` | `anthropic/<model>` (e.g. `anthropic/claude-sonnet-4-5`) | `ANTHROPIC_API_KEY` | Yes (default) |
| `openai` | `openai/<model>` (e.g. `openai/gpt-4o-mini`) | `OPENAI_API_KEY` | Yes |
| `gemini` | `gemini/<model>` (e.g. `gemini/gemini-2.5-flash`) | `GEMINI_API_KEY` (or `GOOGLE_API_KEY`) | Yes |
| `ollama` | `ollama/<model>` (e.g. `ollama/qwen2.5-coder`) + `api_base` | `PINION_OLLAMA_URL` (default `http://localhost:11434`) | Yes |
| `enterprise-gateway` | `openai/<model>` + custom `api_base` + custom `api_key` | `PINION_GATEWAY_URL`, `PINION_GATEWAY_API_KEY` | **Wired but inactive by default** |

### 7.2 The `enterprise-gateway` slot — concrete spec

> **Status (v1):** This branch is implemented in code but is not selected by default. It ships disabled. Switching is environment-only — no code changes required.

**Assumption.** The internal LLM gateway is **OpenAI-compatible** (it accepts `POST /v1/chat/completions` with the OpenAI request schema and an `Authorization: Bearer <key>` header). This is the most common gateway pattern (vLLM, Together, Anyscale, FastChat, and most enterprise LLM proxies adopt it).

**Implementation.** `resolve_litellm_model()` for `provider == "enterprise-gateway"`:

```python
return (
    f"openai/{config.model}",
    {
        "api_base": config.api_base,         # from PINION_GATEWAY_URL
        "api_key": config.api_key.get_secret_value(),  # from PINION_GATEWAY_API_KEY
        "custom_llm_provider": "openai",
    },
)
```

**Activation procedure (when policy permits).** The user sets:

```bash
export PINION_LLM_PROVIDER=enterprise-gateway
export PINION_LLM_MODEL=<gateway-model-name, e.g. claude-sonnet-4-5>
export PINION_GATEWAY_URL=https://internal-llm.example.com/v1
export PINION_GATEWAY_API_KEY=<token>
```

No code change. `health_check --probe true` should round-trip a minimal message and return `ok: true`.

**Testing in v1.** A mock OpenAI-compatible HTTP server is used in integration tests to verify the branch. Real gateway connectivity is **not** tested in CI — that is a Stage-B activation task.

**Known limitations.**
- If the internal gateway is *not* OpenAI-compatible (e.g. a custom RPC), the user must add a thin adapter. This is documented in README → "Internal LLM Gateway".
- If the gateway model has a different system-prompt / JSON-mode dialect, prompt template `synth_input.md` may need a per-provider variant. Hooks for this exist in `prompts/` (filename suffix convention `synth_input.<provider>.md`, fallback to default).

### 7.3 Provider selection algorithm

```
config = LLMProviderConfig(
    provider = env(PINION_LLM_PROVIDER, default="anthropic"),
    model    = env(PINION_LLM_MODEL,    default=<provider default>),
    api_base = env(PINION_GATEWAY_URL or PINION_OLLAMA_URL or None),
    api_key  = env(<provider-specific key env>),
    ...
)
if provider in {"openai", "anthropic", "gemini"} and api_key is None:
    raise LLMConfigError(...)
```

CLI flags `--provider` / `--model` override env. MCP tool inputs do not expose provider — provider is a server-level config.

---

## 8. Environment Variables (full list)

| Name | Default | Description |
|---|---|---|
| `PINION_LLM_PROVIDER` | `anthropic` | One of `anthropic`, `openai`, `gemini`, `ollama`, `enterprise-gateway`. |
| `PINION_LLM_MODEL` | provider-dependent: `claude-sonnet-4-5` / `gpt-4o-mini` / `gemini-2.5-flash` / `qwen2.5-coder` / *(unset)* | Model identifier. |
| `PINION_LLM_TEMPERATURE` | `0.2` | LLM temperature. |
| `PINION_LLM_MAX_RETRIES` | `2` | LiteLLM retries. |
| `ANTHROPIC_API_KEY` | *(unset)* | Required when `provider=anthropic`. |
| `OPENAI_API_KEY` | *(unset)* | Required when `provider=openai`. |
| `GEMINI_API_KEY` | *(unset)* | Required when `provider=gemini`. `GOOGLE_API_KEY` is accepted as a fallback. |
| `PINION_OLLAMA_URL` | `http://localhost:11434` | Ollama server URL. |
| `PINION_GATEWAY_URL` | *(unset)* | Internal gateway base URL (must end in `/v1` if OpenAI-compatible). |
| `PINION_GATEWAY_API_KEY` | *(unset)* | Internal gateway token. |
| `PINION_MAX_ROUNDS` | `3` | Max LLM synthesis rounds per cycle. |
| `PINION_DEFAULT_THRESHOLD` | `0.8` | Default coverage threshold. |
| `PINION_SANDBOX_TIMEOUT` | `5.0` | Per-case sandbox wall-clock seconds. |
| `PINION_SANDBOX_MEMORY_MB` | `256` | Per-case memory limit (RLIMIT_AS). |
| `PINION_LOG_LEVEL` | `INFO` | Standard Python logging level for stderr logs. |
| `PINION_PROMPT_DIR` | *(packaged dir)* | Override directory containing prompt templates. |

---

## 9. Error Codes & Domain Exceptions

All custom exceptions inherit `PinionError`. Each maps to:
- a numeric `error_code` for CLI exit codes / MCP JSON-RPC error data,
- a structured message,
- a hint string suitable for human display.

| Class | `error_code` | CLI exit | Typical cause | Hint |
|---|---|---|---|---|
| `PinionError` | 1 | 1 | Generic / unmapped | "Internal Pinion error. Re-run with `--quiet=false`." |
| `AnalyzerError` | 3 | 3 | File not found, parse error, function not found, impure-without-flag | "Check the path and function name. Pass `--allow-impure` to opt in." |
| `SynthesisError` | 4 | 4 | LLM returned non-JSON, schema validation failed, zero valid cases | "Check `PINION_LLM_PROVIDER` / API key. See `pinion-mcp health_check`." |
| `SandboxError` | 5 | 5 | Generic sandbox failure | "Check `PINION_SANDBOX_TIMEOUT` and `PINION_SANDBOX_MEMORY_MB`." |
| `SandboxTimeout` | 51 | 5 | Per-case timeout | "Increase `PINION_SANDBOX_TIMEOUT` or pick smaller inputs." |
| `SandboxResourceLimit` | 52 | 5 | RLIMIT_AS hit | "Increase `PINION_SANDBOX_MEMORY_MB`." |
| `SandboxCrash` | 53 | 5 | Driver process crashed (segfault, fatal import) | "Inspect `BehaviorCapture.stderr` for traceback." |
| `CoverageError` | 6 | 6 | `coverage.py` failed to start / measure | "Ensure no other coverage instance is active." |
| `LLMConfigError` | 7 | 7 | Missing API key, unknown provider | "Set `ANTHROPIC_API_KEY` or change `PINION_LLM_PROVIDER`." |
| `EmitterError` | 8 | 6 | Generated pytest file fails self-check | "Open an issue with the failing capture." |

MCP JSON-RPC mapping:
```json
{
  "jsonrpc": "2.0",
  "id": <request-id>,
  "error": {
    "code": -32000 - <error_code>,
    "message": "<exception message>",
    "data": {"hint": "<hint>", "exception_class": "<class name>"}
  }
}
```

---

## 10. Security Model

### 10.1 Threat model (v1)

- **In scope:** Accidental damage from running unfamiliar legacy code (infinite loops, runaway memory, incidental file writes, unintentional outbound network calls).
- **Out of scope:** A determined adversary running malicious Python in the sandbox. v1 sandbox is process-level; it is **not** a security boundary against hostile code. Users must read code before pointing Pinion at it.

### 10.2 Controls

| Control | Mechanism | Limitation |
|---|---|---|
| CPU time | `resource.RLIMIT_CPU` | Posix-only. macOS enforces; Windows skipped. |
| Wall-clock | `subprocess.communicate(timeout=...)` | Always available. |
| Memory | `resource.RLIMIT_AS` | Posix-only. |
| File descriptors | `resource.RLIMIT_NOFILE` | Posix-only. |
| Environment | Env whitelist | Bypassable by code that hard-codes paths. |
| Network | `socket.socket` monkey-patch raising `OSError` | Bypassable by C extensions or `os.system`. |
| Working dir | `tempfile.mkdtemp()` per-case | Not a chroot. |

### 10.3 Recommendations to the user (in README)

- Run on disposable workstations or CI ephemeral runners.
- Never run Pinion as root.
- Treat output diffs as untrusted until reviewed.
- Refuse `--allow-impure` unless you understand what the function does.

### 10.4 Logging & secrets

- API keys never appear in logs (Pydantic `SecretStr`).
- LLM prompts and completions are NOT logged at default `INFO` level. Set `PINION_LOG_LEVEL=DEBUG` to see them.
- The emitted pytest file does **not** include any LLM completion text — only synthesized inputs and observed outputs.

---

## 11. Test Strategy

### 11.1 Unit tests

- `analyzer`: Golden-file tests over a fixture directory `tests/fixtures/analyzer/*.py`. For each fixture, `expected.json` holds the canonical `FunctionProfile` minus `source_hash`.
- `emitter`: Snapshot tests. Given a fixed `FunctionProfile + cases + captures + coverage`, the emitted pytest string must be byte-stable.
- `models`: Round-trip JSON serialization for every model.
- `providers`: Table-driven tests for `resolve_litellm_model` for all 4 providers.
- `coverage_check`: Tests using a small in-package fixture function with known branches.

### 11.2 Integration tests

- A mock LiteLLM provider (`pytest-mock`) returns canned `InputCase` JSON. Verifies the full engine cycle for the demo function.
- Sandbox integration: real subprocess, run on `tests/fixtures/sandbox/divide.py` and `tests/fixtures/sandbox/sleeper.py` (timeout test).
- MCP integration: launch the FastMCP server in-process, send a `characterize_function` JSON-RPC call, assert response shape.
- `enterprise-gateway` branch: a `pytest-httpserver` mock that emulates `/v1/chat/completions` responds with a canned `InputCase` JSON; we run with `PINION_LLM_PROVIDER=enterprise-gateway` and assert the call hits the mock.

### 11.3 Demo / E2E

- `examples/legacy_calc.py` (intentional pure functions with branches and exceptions) — smoke test in CI.
- One real OSS legacy function — see §12.

### 11.4 Coverage policy

- Aim for `>= 85%` line coverage on `pinion/*.py` (excluding `pinion/_sandbox_driver.py` which runs out-of-process).
- Synthesizer is mocked; LLM round-trip is tested only in integration with a mock server.

---

## 12. Demo Scenarios (real OSS candidates)

### 12.1 Primary demo — `werkzeug.urls.url_unparse`

- **Why:** Pure function (no I/O), 5+ branches, well-known library, public API, easy to reason about.
- **Source:** `werkzeug/urls.py` from Werkzeug 2.x.
- **Expected outcome:** Pinion synthesizes ~8-10 inputs covering normal URLs, empty components, IPv6 hosts, and edge cases. Generated pytest passes against the current Werkzeug version.

### 12.2 Secondary demo — `flask.helpers.get_root_path` (boundary-rich pure path computation)

- **Why:** Pure-ish, single argument, depends on `sys.modules` lookup — exercises the impure detector. We will document it as a "borderline" case requiring `--allow-impure`.

### 12.3 Negative demo — `requests.get`

- **Why:** Demonstrates the impure-refuse path. Pinion must refuse with `AnalyzerError` and a clear hint pointing the user to `--allow-impure` (and warning that v1 cannot guarantee correctness for impure functions).

### 12.4 Acceptance criteria for the demo

For the primary demo:
1. CLI run completes in `< 60s` on a developer laptop with Anthropic provider.
2. Generated pytest file passes (`pytest tests/test_url_unparse_pinned.py`) when imported against the same Werkzeug version.
3. Coverage report shows `>= 0.85` line coverage and `>= 0.75` branch coverage.
4. The README includes a recorded transcript.

---

## 13. Roadmap (v2 / v3, non-binding)

### v2 (target: ~6 weeks after v1)

- Class methods + instance state, opt-in.
- Side-effect handling: user-supplied mock adapters (a `pinion.mocks.Registry` with a small DSL).
- Golden-master diff mode: re-run pinned tests against a refactor candidate, surface behavioral diffs in a structured report.
- TypeScript support via tree-sitter (separate package `pinion-ts`).
- Caching layer keyed by `source_hash` to skip re-synthesis on unchanged source.

### v3 (target: ~3-6 months)

- Java + JUnit emitter.
- Property-based test generation (Hypothesis strategy synthesis).
- VS Code extension wrapping the MCP server.
- Internal-gateway adapter pluggability for non-OpenAI-compatible enterprise endpoints.

---

## Appendix A — File layout (canonical)

```
pinion/
├── LICENSE
├── README.md
├── pyproject.toml
├── .gitignore
├── docs/
│   └── SPEC.md                 # this file
├── examples/
│   └── legacy_calc.py          # demo target
├── pinion/
│   ├── __init__.py
│   ├── models.py
│   ├── exceptions.py
│   ├── analyzer.py             # builder fills in
│   ├── synthesizer.py          # builder fills in
│   ├── sandbox.py              # builder fills in
│   ├── _sandbox_driver.py      # builder fills in
│   ├── coverage_check.py       # builder fills in
│   ├── emitter.py              # builder fills in
│   ├── engine.py               # builder fills in
│   ├── providers.py            # builder fills in
│   ├── cli.py                  # builder fills in
│   ├── mcp_server.py           # builder fills in
│   └── prompts/
│       └── synth_input.md
└── tests/
    ├── unit/
    ├── integration/
    └── fixtures/
```

## Appendix B — Definition of Done for v1

- [ ] All public APIs in §3 implemented and unit-tested.
- [ ] All Pydantic models in §4 implemented with `extra="forbid"` and round-trip JSON tested.
- [ ] All 3 MCP tools registered and pass an in-process JSON-RPC integration test.
- [ ] CLI passes `pinion --help`, `pinion characterize examples/legacy_calc.py --function add` end-to-end with mocked LLM.
- [ ] `enterprise-gateway` branch passes its mock-server integration test (proves the branch works without a real internal gateway).
- [ ] Demo §12.1 produces a passing pytest file in CI.
- [ ] README quickstart works copy-paste.
- [ ] Apache 2.0 LICENSE present.

---

## Builder Notes (core-builder, 2026-05-04)

These are conservative, narrowly-scoped adjustments made by the
`pinion-core-builder` agent during implementation. They do not relax any
contract; they document the precise shape of v1's first cut.

1. **`analyzer.profile_function` accepts both `str` and `Path`.** SPEC §3.1
   types `file_path` as `str`. The implementation accepts any path-like
   (str, `pathlib.Path`) and stores `str(path.resolve())` in
   `FunctionProfile.file_path`. Engine callers continue to work with str.

2. **`synthesizer.synthesize_inputs` uses dependency injection via
   `LLMClientProtocol`.** SPEC §3.2 wires LiteLLM directly using
   `LLMProviderConfig`. The implementation defines a
   `typing.Protocol` (`complete(messages, **kw) -> str`,
   `health_check() -> dict`) and takes the client as a positional
   argument. The runtime-builder owns the concrete LiteLLM-backed client
   in `pinion.llm_client`; the engine resolves it via
   `LLMProviderConfig` and passes it down. This decoupling lets the
   synthesizer be unit-tested with a fake client and lets us switch
   transports later without touching synthesis logic. Function
   signature:

   ```python
   def synthesize_inputs(
       profile: FunctionProfile,
       max_cases: int,
       llm_client: LLMClientProtocol,
       missing_branches: list | None = None,
       previous_attempts: list[InputCase] | None = None,
       *,
       temperature: float = 0.2,
       max_tokens: int = 4096,
       extra_llm_kwargs: dict | None = None,
   ) -> list[InputCase]
   ```

3. **`emitter.emit_pytest` signature matches the runtime-engine call site.**
   SPEC §3.5 lists `(profile, cases, captures, coverage, module_import_path=None)`.
   The implementation exposes the user-mission shape
   `(profile, captures, imports=None)` for positional calls and
   keyword-only `cases=`, `coverage=`, `module_import_path=`,
   `include_timestamp=` to satisfy SPEC's needs. When `cases` is omitted
   the emitter falls back to a stub case derived from each capture's
   `input_case_id` (degraded but non-failing); the engine should always
   pass `cases` explicitly. `include_timestamp=False` produces
   byte-stable output for golden tests.

4. **`coverage_check` exposes both `measure` (SPEC §3.4) and
   `measure_coverage` (mission alias).** Both run the function
   in-process inside a `coverage.Coverage(branch=True)` session. The
   target module is imported *inside* the session so the function's
   `def` line is counted. v1 trusts the engine's purity gate; impure
   targets reach this module only via `--allow-impure`.

5. **Branch counting is slightly broader than SPEC §3.1's enumeration.**
   We count `If, IfExp, For, AsyncFor, While, Try, ExceptHandler, With,
   AsyncWith, BoolOp, Match`. `ExceptHandler` is added so a `try` with
   N handlers contributes N+1 branches (one per handler plus the try);
   this matches the user mission's explicit "if/elif/else/while/for/
   try/except" list and lets the LLM aim at exception-path coverage.

6. **Impure-prefix set is broader than SPEC §1.4.** SPEC names
   `os, sys, socket, requests, urllib, httpx, subprocess, open, sqlite3,
   psycopg2, pymysql, redis, pathlib`. The analyzer additionally flags
   `urllib2, urllib3, http, pickle, shutil, tempfile, io` and the bare
   builtins `open, input, exec, eval`. This is conservative — false
   positives are recoverable via `--allow-impure`; false negatives let
   unsafe code slip into the in-process coverage session.

7. **JSON extraction is robust to fenced and prose-wrapped LLM output.**
   The synthesizer first tries plain JSON, then a ```` ```json ```` /
   ```` ``` ```` fence, then a string-aware brace scan. A single retry
   with a stricter "valid JSON only" reminder is performed before
   raising `SynthesisError`, per the mission spec.

8. **Tests added (30 total) all pass with `pytest`, `pydantic`, and
   `coverage` installed.** No `tree-sitter`, `litellm`, or `mcp` is
   imported by the four core modules; the synthesizer's only
   third-party touchpoint is `pydantic.ValidationError`.
