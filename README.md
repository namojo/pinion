# Pinion

> **Pin legacy code in place — so you can finally refactor it.**

[![License: Apache 2.0](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-informational.svg)](https://www.python.org/)
[![MCP](https://img.shields.io/badge/protocol-MCP-7c3aed.svg)](https://modelcontextprotocol.io/)
[![PyPI](https://img.shields.io/badge/pypi-coming%20soon-lightgrey.svg)](#)

Pinion is an **AI-powered characterization test generator** that reads a Python function, synthesizes representative inputs, captures the function's actual behavior in a sandbox, and emits a self-contained `pytest` file that pins that behavior. It runs as a CLI and as a stdio Model Context Protocol (MCP) server, so it works inside Claude Code, Codex CLI, Gemini CLI, and any harness that speaks MCP.

---

## Why Pinion

Legacy modernization has a chicken-and-egg problem. To refactor safely you need tests. To write tests you need to understand the code. To understand the code you need to refactor it. Most teams stall here for years.

Existing tools have not closed this gap:

- **ApprovalTests / pinning-test libraries** require a human to choose the inputs.
- **Hypothesis / property-based testing** requires a human to write strategies.
- **EvoSuite** is Java-only and search-based.
- **Vendor AI assistants** can suggest tests in chat, but they don't run, validate coverage, or pin behavior.

Pinion treats *input selection* as a reasoning task and gives it to an LLM — then validates the result with deterministic tools (AST analysis, sandboxed execution, `coverage.py`) before emitting a regular `pytest` file you can read, edit, and commit.

The AI component is essential, not decorative: removing it leaves you with a sandbox that has nothing to run.

---

## Quickstart

### Install

```bash
pip install pinion-mcp
```

### Use as a CLI

Pick whichever LLM you already have access to — Anthropic Claude, OpenAI ChatGPT, or Google Gemini:

```bash
# (a) Anthropic Claude — default
export ANTHROPIC_API_KEY="sk-ant-..."

# (b) OpenAI / ChatGPT
export PINION_LLM_PROVIDER=openai
export OPENAI_API_KEY="sk-..."

# (c) Google Gemini (free tier available at https://aistudio.google.com/apikey)
export PINION_LLM_PROVIDER=gemini
export GEMINI_API_KEY="AIza..."
```

```bash
# Generate pinned tests for one function
pinion characterize ./legacy/order_service.py \
  --function calculate_total \
  --out tests/test_order_service_pinned.py

# Generate tests for every pure top-level function in a module
pinion characterize ./legacy/order_service.py \
  --out tests/test_order_service_pinned.py
```

### Use as an MCP server

Register Pinion with Claude Code:

```bash
claude mcp add pinion -- pinion-mcp serve
```

Then, inside Claude Code:

> "Use pinion to characterize `legacy/order_service.py::calculate_total` and write the tests to `tests/test_order_service_pinned.py`."

Pinion exposes three MCP tools:

- `characterize_function(file_path, function_name, ...)`
- `characterize_module(file_path, ...)`
- `health_check(probe=False)`

The same setup works with Codex CLI, Gemini CLI, and `revfactory/harness` — anything that mounts a stdio MCP server.

---

## How it works

```
  +-----------+     +------------+     +-----------+     +------------+     +----------+
  | analyzer  | --> | synthesizer | -->|  sandbox  | --> | coverage   | --> | emitter  |
  | (AST)     |     | (LLM)       |    | (subproc  |     | (line+arc) |     | (pytest) |
  | profile   |     | inputs      |    |  + rlimit)|     | gate       |     | code     |
  +-----------+     +------------+     +-----------+     +------------+     +----------+
        deterministic         LLM               deterministic              deterministic

         If coverage < threshold, the synthesizer is invoked again with
         the missing branches as additional context. Up to 3 rounds.
```

1. **Profile.** Static AST analysis pulls the signature, type hints, docstring, branch structure, and external calls.
2. **Synthesize.** The profile (not the source) is sent to the LLM together with the missing-branch hints. The LLM returns a JSON list of input cases, each with a rationale and a category (`normal`, `boundary`, `exception`). The output is validated against a Pydantic schema before it is trusted.
3. **Capture.** Each input is executed in a fresh subprocess with CPU, memory, file-descriptor, environment, and network limits in place. Return values, exceptions, and stdout/stderr tails are captured.
4. **Validate.** `coverage.py` measures line and branch coverage. If we are below threshold (default 0.8), the synthesizer is asked for more cases targeting the missing branches.
5. **Emit.** A clean, reviewable `pytest` file is produced with one test per pinned case.

---

## Limitations (v1, honest)

Pinion v1 is intentionally narrow:

- **Python only.** Java and TypeScript are on the roadmap.
- **Pure functions only.** Pinion refuses to characterize functions that touch the filesystem, network, databases, or `subprocess` — by default. You can opt in with `--allow-impure`, but v1 makes no correctness guarantees for those cases.
- **Top-level functions only.** Class methods and instance state are deferred to v2.
- **Process-level sandbox, not a security boundary.** Run Pinion only on code you have read, on disposable workstations or CI runners. The sandbox protects you from runaway loops and accidental I/O, not from a determined adversary.
- **macOS and Linux.** Windows works only in best-effort mode (no `resource.setrlimit`).

These boundaries are explicit in the SPEC ([`docs/SPEC.md`](docs/SPEC.md)) and in the code paths themselves — Pinion will refuse, not silently degrade.

---

## LLM Providers

Pinion supports five LLM backends through a single interface — you only set environment variables, never edit code:

| Provider | `PINION_LLM_PROVIDER` | Default model | Notes |
|---|---|---|---|
| Anthropic Claude (default) | `anthropic` | `claude-sonnet-4-5` | `ANTHROPIC_API_KEY` required |
| OpenAI / ChatGPT | `openai` | `gpt-4o-mini` | `OPENAI_API_KEY` required |
| Google Gemini | `gemini` | `gemini-2.5-flash` | `GEMINI_API_KEY` (or `GOOGLE_API_KEY`). Free tier at [aistudio.google.com/apikey](https://aistudio.google.com/apikey) |
| Local Ollama | `ollama` | `qwen2.5-coder` | `PINION_OLLAMA_URL` (default `http://localhost:11434`) |
| Internal Enterprise Gateway | `enterprise-gateway` | _(set explicitly)_ | OpenAI-compatible endpoint, see below |

Override the default model any time with `PINION_LLM_MODEL=<model-name>`.

### Internal Enterprise Gateway

The `enterprise-gateway` slot is wired in v1 but **inactive by default**. To use a private internal LLM gateway (assuming OpenAI-compatible API), set:

```bash
export PINION_LLM_PROVIDER=enterprise-gateway
export PINION_LLM_MODEL=<gateway-model-name>
export PINION_GATEWAY_URL=https://internal-llm.example.com/v1
export PINION_GATEWAY_API_KEY=<token>
```

No code change is required. `pinion-mcp` exposes a `health_check(probe=true)` tool to verify connectivity.

If your internal gateway is *not* OpenAI-compatible, add a thin adapter — the abstraction lives in `pinion/providers.py`.

---

## Configuration

All configuration is via environment variables. See [`docs/SPEC.md` §8](docs/SPEC.md) for the complete list. Key ones:

```bash
PINION_LLM_PROVIDER=anthropic            # anthropic | openai | gemini | ollama | enterprise-gateway
PINION_LLM_MODEL=claude-sonnet-4-5       # provider-specific
PINION_DEFAULT_THRESHOLD=0.8             # coverage gate
PINION_MAX_ROUNDS=3                      # max LLM re-synthesis rounds
PINION_SANDBOX_TIMEOUT=5.0               # seconds per case
PINION_SANDBOX_MEMORY_MB=256             # RLIMIT_AS per case
```

---

## Dogfooding

We point Pinion at Pinion. The full report — including two real limitations the run surfaced and the fix we already shipped because of them — lives at [`examples/dogfooding/README.md`](examples/dogfooding/README.md).

| Run | Mode | Target | Outcome |
|---|---|---|---|
| 1 | v1 (function) | `pinion.providers.resolve_litellm_model` | Pinned successfully — but exposed the **JSON-only input contract** limitation when the function takes a typed-class argument (motivates v2.2) |
| 2 | v2 (method)   | `examples.demo_legacy_class.Cart.total` | 100% coverage in 1 LLM round; 6/8 emitted tests pass — exposed a v2.0 **setup-vs-method exception attribution** bug we are fixing in v2.0.1 |

The dogfooding run also forced one user-visible default change: `DEFAULT_MAX_TOKENS` was raised from 4096 to 8192 in `pinion/synthesizer.py` after Gemini truncated long routing-function responses.

The point of dogfooding is not "the tool worked perfectly." It is "the tool worked, and here is exactly where it does not." Both runs are reproducible with the Gemini free tier (under $0 total).

---

## Roadmap

**v2 (next)**
- Class methods and instance state.
- User-supplied mock adapters for I/O-heavy functions.
- Golden-master diff mode: re-run pinned tests against a refactor candidate and surface behavioral diffs.
- Source-hash caching to skip re-synthesis on unchanged code.

**v3**
- TypeScript support via tree-sitter.
- Java + JUnit emitter.
- Property-based test synthesis (Hypothesis strategies).
- VS Code extension.

The full roadmap is in [`docs/SPEC.md` §13](docs/SPEC.md).

---

## Contributing

Pinion is Apache 2.0 licensed and welcomes contributions. The design contract is frozen in [`docs/SPEC.md`](docs/SPEC.md); please read it before opening a PR that changes interfaces. For bug fixes and additional fixtures, just open an issue or PR.

---

## License

Apache License 2.0. See [LICENSE](LICENSE).
