# Pinion User Guide

> **What is Pinion?**
> Pinion is a tool that points an LLM at a Python function (or class method) you don't dare touch and walks away with a `pytest` file that locks in its current behaviour. Refactor afterwards and any drift fails the test.
>
> One sentence: *"AI lays a regression safety-net before you refactor."*

This guide is for first-time users. If you can read Python and use a terminal, you can follow along.

🇰🇷 [한국어 사용자 매뉴얼은 여기로 →](USER_GUIDE_kr.md)

---

## Contents

1. [What problem Pinion solves](#1-what-problem-pinion-solves)
2. [Install](#2-install)
3. [Get an API key (pick one of three)](#3-get-an-api-key-pick-one-of-three)
4. [Pick an LLM — environment variables](#4-pick-an-llm--environment-variables)
5. [First run — the 1-minute demo](#5-first-run--the-1-minute-demo)
6. [Using Pinion on your own functions (v1)](#6-using-pinion-on-your-own-functions-v1)
7. [Generating tests for class methods (v2.0)](#7-generating-tests-for-class-methods-v20)
8. [Using Pinion as an MCP server](#8-using-pinion-as-an-mcp-server)
9. [FAQ](#9-faq)
10. [Troubleshooting](#10-troubleshooting)

---

## 1. What problem Pinion solves

Imagine your codebase has an old function with no tests. You want to refactor it but you're scared.

- To refactor safely, you need tests.
- To write tests, you need to understand the code.
- To understand the code, you have to risk touching it.

This chicken-and-egg loop is why so many teams freeze on legacy work for years.

**Pinion automates the starting move.** Point it at a function and it:

1. Reads the code and reasons about *what inputs would meaningfully exercise this function*.
2. Synthesises a variety of inputs and runs them in an isolated subprocess.
3. Captures the actual outputs (return values, exceptions, stdout) and emits them as a real pytest file.
4. From now on, if you refactor and break behaviour, the tests fail and tell you which input changed.

---

## 2. Install

### Requirements

- Python 3.11 or newer
- macOS or Linux (Windows works in best-effort mode)
- One LLM API key (next section)

### Commands

```bash
# 1) virtual environment (recommended)
python3 -m venv .venv
source .venv/bin/activate     # Windows: .venv\Scripts\activate

# 2) install Pinion
pip install pinion-mcp

# 3) verify
pinion --version
pinion --help
```

> 💡 Until the PyPI release lands, install directly from GitHub:
> ```bash
> git clone https://github.com/namojo/pinion.git
> cd pinion
> pip install -e .
> ```

---

## 3. Get an API key (pick one of three)

Pinion supports five LLM backends. Use whichever you already have, or grab the free Gemini tier if you're starting fresh.

### (a) Anthropic Claude

- Console: https://console.anthropic.com/
- Free credits: ~$5 for new accounts (subject to change)
- Key prefix: `sk-ant-...`
- Why pick it: Pinion's default. Best accuracy on complex functions.

### (b) OpenAI / ChatGPT

- Console: https://platform.openai.com/api-keys
- Free credits: subject to change
- Key prefix: `sk-...`
- Why pick it: convenient if you already have a ChatGPT subscription.

### (c) Google Gemini ⭐ free tier recommended

- Console: https://aistudio.google.com/apikey
- Free tier: 15 requests/minute, 1500/day on `gemini-2.5-flash`
- Key prefix: `AIza...`
- Why pick it: $0 to start. Fastest responses.

> 🔒 **Treat API keys like passwords.** Never commit them to git. Keep them in `.env` or as exported env vars only.

---

## 4. Pick an LLM — environment variables

Set **one** of these in your shell.

```bash
# (a) Anthropic Claude (default — no PINION_LLM_PROVIDER needed)
export ANTHROPIC_API_KEY="sk-ant-..."

# (b) OpenAI / ChatGPT
export PINION_LLM_PROVIDER=openai
export OPENAI_API_KEY="sk-..."

# (c) Google Gemini
export PINION_LLM_PROVIDER=gemini
export GEMINI_API_KEY="AIza..."

# (d) Local Ollama (offline)
export PINION_LLM_PROVIDER=ollama
# optionally: export PINION_OLLAMA_URL="http://localhost:11434"

# (e) Internal enterprise gateway (OpenAI-compatible — wired but inactive by default)
export PINION_LLM_PROVIDER=enterprise-gateway
export PINION_LLM_MODEL="<gateway-side model name>"
export PINION_GATEWAY_URL="https://internal-llm.example.com/v1"
export PINION_GATEWAY_API_KEY="<token>"
```

To make the setting permanent, add the `export` line to `~/.zshrc` or `~/.bashrc`.

---

## 5. First run — the 1-minute demo

```bash
cd pinion
bash examples/demo_run.sh
```

If a key is set the demo calls a real LLM, otherwise it falls back to an offline mock. Either path produces ~8 synthesised cases that all pass:

```
==== Pinion demo ====
[1/5] Profiling slugify...
[2/5] Synthesising 8 input cases via LLM...
[3/5] Executing in sandbox...
[4/5] Measuring coverage... (line 100%, branch 87%)
[5/5] Emitting pytest file → examples/test_slugify_pinned.py
====================
Result: 8/8 cases captured, coverage sufficient. Done in ~3s.

$ pytest examples/test_slugify_pinned.py
========================== 8 passed in 0.05s ==========================
```

If you see this, Pinion is healthy. 🎉

---

## 6. Using Pinion on your own functions (v1)

### Simplest form

```bash
pinion characterize <python-file> --function <function-name> --out <test-file>
```

### Example — single function

`legacy/payment.py`:

```python
def calculate_discount(price: float, tier: str) -> float:
    if tier == "gold":
        return price * 0.7
    elif tier == "silver":
        return price * 0.85
    elif tier == "bronze":
        return price * 0.95
    else:
        return price
```

Generate regression tests:

```bash
pinion characterize legacy/payment.py \
  --function calculate_discount \
  --out tests/test_payment_pinned.py
```

You now have a parametrised pytest file with one case per tier:

```bash
pytest tests/test_payment_pinned.py
# ========================= 4 passed in 0.03s =========================
```

### Module mode

Drop `--function` to process every pure top-level function in the file:

```bash
pinion characterize legacy/payment.py --out tests/test_payment_pinned.py
```

### Common flags

| Flag | Meaning | Default |
|---|---|---|
| `--function NAME` | Only this function | (process all) |
| `--out PATH` | Where to write the pytest file | `<input>_pinned.py` |
| `--coverage-threshold 0.8` | Coverage gate (0–1) | 0.8 |
| `--max-cases 10` | Max input cases the LLM may produce | 10 |
| `--max-rounds 3` | Re-synthesis rounds when coverage is low | 3 |
| `--allow-impure` | Permit functions that touch I/O (no correctness guarantee) | off |

---

## 7. Generating tests for class methods (v2.0)

v2.0 extends Pinion to **class methods**. Pinion now figures out:

1. How to construct the class instance with reasonable arguments.
2. Which helper methods to call first (e.g. `add_item`, `configure`) to put the instance into a meaningful state.
3. How to invoke the target method and capture its behaviour.

### Simplest form

```bash
pinion characterize <file> --class <ClassName> --method <method> --out <test-file>
```

### Example — `Cart.total`

`shop/cart.py`:

```python
class Cart:
    def __init__(self, currency="USD"):
        self.currency = currency
        self.items = {}
        self.discount_rate = 0.0

    def add_item(self, name, quantity, unit_price):
        if quantity <= 0:
            raise ValueError("quantity must be positive")
        self.items[name] = (quantity, unit_price)

    def apply_discount(self, rate):
        if rate < 0 or rate > 1:
            raise ValueError("rate must be in [0, 1]")
        self.discount_rate = rate

    def total(self):
        gross = sum(q * p for q, p in self.items.values())
        return round(gross * (1.0 - self.discount_rate), 2)
```

```bash
pinion characterize shop/cart.py \
  --class Cart --method total \
  --out tests/test_cart_total_pinned.py
```

The emitted file shares an `@pytest.fixture` per unique setup hash:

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

### Whole-class mode

Drop `--method` to characterise every public method on the class:

```bash
pinion characterize shop/cart.py --class Cart --out tests/test_cart_pinned.py
```

### v2 flags

| Flag | Meaning | Default |
|---|---|---|
| `--class CLASS` | Class to operate on (enables method mode) | (none) |
| `--method METHOD` | Specific method. Drop for all public methods | (none) |
| `--allow-stateful` | Allow methods that mutate instance state | off |

### What v2.0 refuses

These raise `AnalyzerError` so you don't accidentally generate misleading tests:

- **Abstract base classes (`ABC`)** — instances cannot be constructed.
- **Metaclass-heavy classes** — `__new__` / `__init_subclass__` add hidden side effects.
- **Classes whose `__init__` does I/O / network / DB** — refused unless `--allow-impure` is set.

### Known limitations

- **JSON-friendly arguments only.** Constructor and post-init call arguments must be JSON-serialisable (`str`, `int`, `float`, `bool`, `list`, `dict`). Methods that take user-defined-class arguments are properly supported once v2.2 (mock adapters) ships.
- **Inherited helpers are not surfaced as setup candidates.** Helpers defined on a parent class don't appear in the LLM's candidate set. `--include-inherited` is on the v2.1+ list.

### What v2.0.1 fixed (2026-05-06)

We caught one bug in dogfooding: when the LLM put an out-of-range value into a setup helper (e.g. `apply_discount(1.1)`), the resulting `ValueError` was raised inside the fixture, so pytest reported a fixture error instead of a normal test result. v2.0.1 separates **construction-phase** and **post-init-phase** exceptions from **method-phase** exceptions in the sandbox capture. Setup-phase failures are now emitted as inline tests that assert the offending setup call raises directly.

---

## 8. Using Pinion as an MCP server

Pinion ships a stdio Model Context Protocol (MCP) server, so any MCP-aware client can call it from natural-language prompts. **MCP is an open protocol — Pinion is not Claude-only.**

### Compatible clients

| Client | How to register Pinion |
|---|---|
| **Claude Code** (CLI) | `claude mcp add pinion -- pinion-mcp serve` |
| **Claude Desktop** | `~/Library/Application Support/Claude/claude_desktop_config.json` → `"mcpServers": {"pinion": {"command": "pinion-mcp", "args": ["serve"]}}` |
| **Cursor** | `.cursor/mcp.json` with the same `mcpServers` shape |
| **Cline** (VS Code) | Extension settings → MCP Servers → `pinion-mcp serve` |
| **Continue.dev** (VS Code / JetBrains) | `~/.continue/config.json` → `mcpServers` |
| **Codex CLI** (OpenAI) | `~/.codex/config.toml` → `[mcp_servers.pinion]` |
| **Gemini CLI** (Google) | `~/.gemini/settings.json` → `mcpServers` |
| **Zed Editor** | `settings.json` → `context_servers` |
| **`revfactory/harness`** | `harness.yaml` → `mcp_servers:` |
| **Custom client** | Anthropic's `mcp` SDK (Python or TypeScript) — call `pinion-mcp serve` over stdio |

The protocol shape is identical across all of these — only the configuration file location differs.

### Once registered, just talk

> 💬 *"Use pinion to characterise `legacy/payment.py::calculate_discount` and write the tests under `tests/`."*

The client picks the right MCP tool, calls it, and shows you the result.

### MCP tools Pinion exposes

| Tool | What it does |
|---|---|
| `characterize_function` | Generate tests for one function (v1) |
| `characterize_method` | Generate tests for one class method (**v2.0**) |
| `characterize_module` | Generate tests for every pure top-level function in a file |
| `health_check` | Report which provider is configured and whether all required env vars are set (no network probe by default) |

---

## 9. FAQ

### Q1. Can I trust the AI-generated tests blindly?

**No. Pinion locks in *current* behaviour, not *correct* behaviour.** If the function has a bug, the bug is locked in too. Pinion is your refactor safety-net, not a substitute for spec-driven tests. Read the rationale comment on each generated test before committing.

### Q2. What about class methods?

**Supported in v2.0.** Use `--class` and `--method`. See [§7](#7-generating-tests-for-class-methods-v20). Constructor and helper arguments must be JSON-serialisable in v2.0 — user-defined class arguments arrive properly with v2.2 (mock adapters).

### Q3. What about functions that hit external APIs?

**Pinion refuses by default** — sandboxed I/O is risky. Options:

- `--allow-impure` to override (no correctness guarantee).
- Refactor: split the function so the pure logic can be characterised separately. Recommended.
- Wait for v2.2 mock adapters.

### Q4. Can I really use it for free?

**Yes — Gemini's free tier covers ~500 function characterisations per day.** Most functions cost 1–3 LLM calls.

### Q5. My organisation forbids external API calls.

Three options:

1. **Local Ollama**: `PINION_LLM_PROVIDER=ollama` — slow, but no data leaves your machine.
2. **Internal LLM gateway**: `PINION_LLM_PROVIDER=enterprise-gateway` — flip a few env vars when policy allows; no code change.
3. **Wait for policy change**: the LLM is essential, so there is no air-gapped path that still uses Pinion.

### Q6. Can my team use the generated tests without an API key?

**Yes.** The emitted `test_*.py` files are plain pytest. Anyone can run them. Only generation needs an LLM key.

### Q7. What does this cost in practice?

| Provider | Per function | Per 100 functions |
|---|---|---|
| Gemini 2.5 Flash | free (within tier) | free (within tier) |
| Claude Sonnet 4.5 | ~$0.005 | ~$0.50 |
| GPT-4o-mini | ~$0.001 | ~$0.10 |

(Assumes 1–3 LLM calls per function, ~3 KB input and ~2 KB output each.)

---

## 10. Troubleshooting

### "Missing ANTHROPIC_API_KEY" (or similar)

```bash
echo $ANTHROPIC_API_KEY    # blank means the env var didn't propagate
export ANTHROPIC_API_KEY="sk-ant-..."
```

### "Function 'foo' not found"

- Typo in the function name?
- A class method? Use `--class CLASSNAME --method foo` (v2.0+, see [Q2](#q2-what-about-class-methods)).
- An `async def`? Currently unsupported — v2.1 will add it.

### "Sandbox timeout"

Probably an infinite loop or very slow code. Bump the timeout:

```bash
export PINION_SANDBOX_TIMEOUT=30   # seconds
pinion characterize ...
```

### "Coverage insufficient after 3 rounds"

The LLM couldn't reach every branch. Tests are still emitted for what it covered. Try:

```bash
pinion characterize ... --max-cases 20 --max-rounds 5
# or use a stronger model
export PINION_LLM_MODEL=claude-sonnet-4-5
```

### "unterminated JSON object in LLM response"

The LLM hit its output token cap and the response was truncated. Pinion auto-retries once.

- Default cap is 8192 (v2.0.1+, was 4096 before).
- Persistent failures: try a stronger model or reduce `--max-cases`.

### LLM produces weird inputs

Reduce sampling randomness:

```bash
export PINION_LLM_TEMPERATURE=0.0   # fully deterministic
export PINION_LLM_TEMPERATURE=0.7   # creative
```

### "ImportError: attempted relative import" on a packaged module

Pinion currently loads target files via `spec_from_file_location`, which strips package context. Workaround: extract the target function into a self-contained file (see `examples/dogfooding/pinion_resolve_extracted.py` for a real example). Proper fix is on the v2.4 cache-time package-aware-loader list.

---

## See also

- [`SPEC.md`](SPEC.md) — design contract (English)
- [`V2_ROADMAP.md`](V2_ROADMAP.md) — v2.0 ✅ and v2.1–v2.4 design
- [`QA_REPORT.md`](QA_REPORT.md) — quality validation report
- [`../examples/dogfooding/README.md`](../examples/dogfooding/README.md) — Pinion characterising itself, warts and all
- 🇰🇷 [한국어 사용자 매뉴얼](USER_GUIDE_kr.md)

## In one sentence

> One API key + one function + one command = one pytest file. Refactor in confidence.
