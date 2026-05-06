# Pinion

> **Pin legacy code in place — so you can finally refactor it.**

[![License: Apache 2.0](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-informational.svg)](https://www.python.org/)
[![MCP](https://img.shields.io/badge/protocol-MCP-7c3aed.svg)](https://modelcontextprotocol.io/)
[![Tests](https://img.shields.io/badge/tests-112%20passing-success.svg)](#)
[![PyPI](https://img.shields.io/badge/pypi-coming%20soon-lightgrey.svg)](#)

Pinion is an **AI-powered characterization test generator** that reads a Python function, synthesizes representative inputs, captures the function's actual behavior in a sandbox, and emits a self-contained `pytest` file that pins that behavior. It runs as a CLI and as a stdio Model Context Protocol (MCP) server, so it works inside Claude Code, Codex CLI, Gemini CLI, and any harness that speaks MCP.

> 🇰🇷 **한국어 사용자라면 ↓ [한국어 안내](#-한국어-안내) 섹션과 [`docs/USER_GUIDE.md`](docs/USER_GUIDE.md)를 먼저 보세요.**

---

## 🇰🇷 한국어 안내

**Pinion**은 테스트가 없는 Python 레거시 함수·클래스 메서드에 AI가 회귀 안전망(Pytest 파일)을 자동으로 만들어 주는 오픈소스 도구입니다. *"리팩토링하려면 테스트가 필요하고, 테스트를 쓰려면 코드를 이해해야 한다"*는 레거시 모더니제이션의 닭-달걀 문제를 해결합니다.

### 무엇이 다른가요?

기존 OSS 도구의 한계와 Pinion의 차별점:

| 기존 도구 | 한계 | Pinion이 해결하는 방식 |
|---|---|---|
| ApprovalTests · Pinning Test 라이브러리 | 사람이 입력 케이스를 직접 작성해야 함 | LLM이 코드 의미를 이해하고 입력을 자동 합성 |
| Hypothesis (property-based) | 사람이 strategy를 직접 작성해야 함 | AST 분석으로 분기 구조를 파악하고 LLM이 경계값 추론 |
| EvoSuite | Java 전용, 검색 기반 | Python 우선, LLM 추론 + `coverage.py` 게이트 하이브리드 |
| Copilot / 챗봇 식 AI 보조 | 코드 제안만 함, 실행·커버리지·격리 없음 | 결정론(AST·sandbox·coverage)과 LLM을 명확히 분리 |

### 핵심 기능

- **함수 + 클래스 메서드 박제** — Python `ast` + LLM 입력 합성 + 격리 sandbox + `coverage.py` 게이트 + Pytest 파일 자동 생성
- **5개 LLM provider 지원** — Anthropic Claude / OpenAI ChatGPT / **Google Gemini (무료 티어)** / 로컬 Ollama / 사내 LLM 게이트웨이. 환경변수 `PINION_LLM_PROVIDER` 한 줄로 전환
- **MCP 표준 호환** — Claude Code / Codex CLI / Gemini CLI / `revfactory/harness` 등 stdio MCP 서버를 지원하는 모든 환경에서 무수정 동작
- **사내 보안 친화** — stdio 격리, 외부 데이터 송신 0, 사내 LLM 게이트웨이 어댑터(`PINION_LLM_PROVIDER=enterprise-gateway`)가 사전 구성되어 정책 활성화 시 즉시 사용 가능

### 1분 만에 시작하기 (Gemini 무료 티어 기준 — 비용 0원)

```bash
# 1) 설치
pip install -e .   # PyPI 등재 전 임시. 이후엔 `pip install pinion-mcp`

# 2) Google AI Studio에서 무료 키 발급 → https://aistudio.google.com/apikey
export PINION_LLM_PROVIDER=gemini
export GEMINI_API_KEY="AIza..."

# 3) 박제 실행 (예: 레거시 함수)
pinion characterize legacy/foo.py --function bar --out tests/test_bar_pinned.py

# 또는 클래스 메서드 (v2.0)
pinion characterize legacy/cart.py --class Cart --method total --out tests/test_cart_pinned.py

# Claude Code MCP 서버로 등록
claude mcp add pinion -- pinion-mcp serve
```

### 자세한 문서 (한국어 우선)

| 문서 | 설명 |
|---|---|
| [`docs/USER_GUIDE.md`](docs/USER_GUIDE.md) | **쉬운 사용 매뉴얼 (한국어)** — 설치 / 3대 LLM 키 발급법 / CLI / MCP / FAQ / Troubleshooting |
| [`docs/SPEC.md`](docs/SPEC.md) | v1 설계 단일 진리원 (영문, 13 sections) |
| [`docs/V2_ROADMAP.md`](docs/V2_ROADMAP.md) | v2.0~v2.4 + v3 차기 로드맵 (영문) |
| [`examples/dogfooding/README.md`](examples/dogfooding/README.md) | Pinion 자체에 적용한 정직한 한계 보고서 (한 문단 한국어 요약 포함) |
| [`docs/QA_REPORT.md`](docs/QA_REPORT.md) | 품질 검증 리포트 (영문) |

### 진행 현황

- ✅ **v1** (Python pure functions) — 80개 단위 테스트 통과
- ✅ **v2.0** (클래스 메서드) — `@dataclass`·Pydantic·일반 클래스 모두 박제 가능. 30개 테스트 추가 → 110개
- ✅ **v2.0.1** (dogfooding 핫픽스) — setup vs method 예외 귀속 분리. 단위 테스트 2개 추가 → **112개 통과**
- ✅ **5개 LLM provider** — 실제 Gemini 2.5 Flash로 데모 검증 완료
- ⏳ v2.1 async / v2.2 mock adapter / v2.3 golden-master diff / v2.4 source-hash cache (설계 완료, 구현 대기)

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
