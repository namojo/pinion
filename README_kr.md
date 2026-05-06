# Pinion

> **레거시 코드의 현재 동작을 pytest로 고정 — 안심하고 리팩토링하세요.**

[![PyPI](https://img.shields.io/pypi/v/pinion-mcp.svg)](https://pypi.org/project/pinion-mcp/)
[![CI](https://github.com/namojo/pinion/actions/workflows/ci.yml/badge.svg)](https://github.com/namojo/pinion/actions/workflows/ci.yml)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-informational.svg)](https://www.python.org/)
[![MCP](https://img.shields.io/badge/protocol-MCP-7c3aed.svg)](https://modelcontextprotocol.io/)

**Pinion**은 Python 함수·클래스 메서드를 읽고, AI가 입력 케이스를 자동 합성·격리 sandbox에서 실행한 결과를 **자기완결적인 `pytest` 파일로 자동 생성**하는 AI 회귀 테스트 도구입니다. CLI 단독 사용은 물론 stdio MCP(Model Context Protocol) 서버로도 동작하므로 Claude Code, Claude Desktop, Cursor, Cline, Codex CLI, Gemini CLI, Zed, `revfactory/harness` 등 MCP를 지원하는 모든 환경에서 동일하게 사용할 수 있습니다.

> 🇬🇧 [English README is here →](README.md)
> 🇬🇧 [English User Guide →](docs/USER_GUIDE.md) · 🇰🇷 [한국어 사용자 매뉴얼 →](docs/USER_GUIDE_kr.md)

---

## 왜 Pinion인가?

레거시 모더니제이션은 **닭-달걀 문제**입니다.

- 안전하게 리팩토링하려면 → 테스트가 있어야 합니다.
- 테스트를 쓰려면 → 코드를 이해해야 합니다.
- 코드를 이해하려면 → 결국 손대 봐야 합니다.

이 악순환 때문에 많은 팀이 오래된 코드를 몇 년씩 손대지 못합니다. 기존 OSS 도구는 이 갭을 메우지 못했습니다:

| 기존 도구 | 한계 | Pinion이 해결하는 방식 |
|---|---|---|
| ApprovalTests · Pinning Test 라이브러리 | 사람이 입력 케이스를 직접 작성해야 함 | LLM이 코드 의미를 이해하고 입력 케이스 자동 합성 |
| Hypothesis (property-based) | 사람이 strategy를 직접 작성해야 함 | AST 분석으로 분기 구조를 파악하고 LLM이 경계값 추론 |
| EvoSuite | Java 전용, 검색 기반 | Python 우선, LLM 추론 + `coverage.py` 게이트 하이브리드 |
| Copilot · 챗봇식 AI 보조 | 코드 제안만, 실행·커버리지·격리 없음 | 결정론(AST·sandbox·coverage)과 LLM을 명확히 분리 |

Pinion은 *"어떤 입력이 함수의 동작을 가장 잘 드러내는가"*를 LLM의 추론 작업으로 위임하고, 그 결과를 결정론적 도구(AST 분석, 격리 sandbox, `coverage.py`)로 검증한 뒤 사람이 읽고 커밋할 수 있는 평범한 `pytest` 파일로 출력합니다.

AI가 빠지면 도구가 성립 자체가 안 됩니다 — 단순 LLM 래퍼가 아닙니다.

---

## 빠른 시작

### 설치

```bash
pip install pinion-mcp
```

### LLM provider 선택

Pinion은 5개 LLM backend를 지원합니다 — Anthropic Claude / OpenAI ChatGPT / Google Gemini / 로컬 Ollama / 사내 게이트웨이. 이미 가지고 있는 키를 쓰거나, 처음이라면 무료 Gemini를 추천합니다:

```bash
# (a) Anthropic Claude — 기본값
export ANTHROPIC_API_KEY="sk-ant-..."

# (b) OpenAI / ChatGPT
export PINION_LLM_PROVIDER=openai
export OPENAI_API_KEY="sk-..."

# (c) Google Gemini (무료 티어 — https://aistudio.google.com/apikey)
export PINION_LLM_PROVIDER=gemini
export GEMINI_API_KEY="AIza..."
```

### 함수에 회귀 테스트 생성 (v1)

```bash
pinion characterize ./legacy/order_service.py \
  --function calculate_total \
  --out tests/test_order_service_pinned.py
```

`--function`을 생략하면 모듈의 모든 pure top-level 함수에 대해 테스트가 생성됩니다.

### 클래스 메서드에 회귀 테스트 생성 (v2.0)

```bash
pinion characterize ./legacy/cart.py \
  --class Cart --method total \
  --out tests/test_cart_total_pinned.py
```

`--method`를 생략하면 클래스의 모든 public 메서드가 처리됩니다. Pinion은 **인스턴스 생성자 인자 자동 결정** + **헬퍼 메서드(예: `add_item`, `apply_discount`) 사전 호출 시퀀스 자동 합성**까지 처리합니다. 일반 클래스, `@dataclass`, `pydantic.BaseModel` 모두 지원합니다.

### MCP 서버로 사용

```bash
claude mcp add pinion -- pinion-mcp serve
```

이제 MCP 호환 클라이언트에서 자연어로 호출하면 됩니다:

> *"legacy/order_service.py의 calculate_total 함수에 pinion으로 회귀 테스트를 만들어 tests 폴더에 저장해줘."*

Pinion이 제공하는 MCP 도구 4가지:

- `characterize_function(file_path, function_name, …)` — v1
- `characterize_method(file_path, class_name, method_name, …)` — **v2.0**
- `characterize_module(file_path, …)`
- `health_check(probe=False)`

다음 섹션에 각 MCP 클라이언트별 등록법이 있습니다.

---

## MCP 클라이언트별 등록법

MCP는 공개 표준 프로토콜이라 **Pinion은 Claude 전용이 아닙니다**. stdio MCP를 지원하는 어떤 클라이언트에서도 동작합니다.

| 클라이언트 | 등록 방법 |
|---|---|
| **Claude Code** (CLI) | `claude mcp add pinion -- pinion-mcp serve` |
| **Claude Desktop** (앱) | `~/Library/Application Support/Claude/claude_desktop_config.json` 의 `mcpServers`에 `"pinion": {"command": "pinion-mcp", "args": ["serve"]}` 추가 |
| **Cursor** | 프로젝트 루트에 `.cursor/mcp.json` 생성 후 같은 형식 |
| **Cline** (VS Code 확장) | 확장 설정 → MCP Servers → `pinion-mcp serve` 추가 |
| **Continue.dev** (VS Code/JetBrains) | `~/.continue/config.json` 의 `mcpServers` 항목 |
| **Codex CLI** (OpenAI) | `~/.codex/config.toml` 의 `[mcp_servers.pinion]` 블록 |
| **Gemini CLI** (Google) | `~/.gemini/settings.json` 의 `mcpServers` 객체 |
| **Zed Editor** | `settings.json` 의 `context_servers` 섹션 |
| **`revfactory/harness`** | `harness.yaml` 의 `mcp_servers:` 항목 |
| **커스텀 클라이언트** | Anthropic 공식 `mcp` SDK (Python·TypeScript)로 stdio 호출 |

페이로드 구조는 동일하고, 클라이언트별 설정 파일 위치만 다릅니다.

---

## 동작 원리

```
  +-----------+     +------------+     +-----------+     +------------+     +----------+
  | analyzer  | --> | synthesizer| --> |  sandbox  | --> | coverage   | --> | emitter  |
  | (AST)     |     | (LLM)      |     | (subproc  |     | (line+arc) |     | (pytest) |
  | profile   |     | inputs     |     |  + rlimit)|     | gate       |     | code     |
  +-----------+     +------------+     +-----------+     +------------+     +----------+
        결정론              LLM             결정론              결정론           결정론

         커버리지가 임계값 미만이면 부족한 분기를 컨텍스트로 추가하여
         synthesizer를 다시 호출합니다 (최대 3 라운드).
```

1. **Profile.** 정적 AST 분석으로 시그니처·타입 힌트·docstring·분기 구조·외부 호출을 추출합니다. 클래스 메서드(v2.0)는 `ClassProfile`도 함께 산출합니다.
2. **Synthesize.** 프로파일(소스가 아니라)을 LLM에 전달하고 미커버 분기 힌트를 함께 보냅니다. LLM은 입력 케이스 JSON 리스트를 반환하며, 메서드 모드에서는 각 케이스에 인스턴스를 만들고 헬퍼 메서드를 호출하는 `setup` 블록이 포함됩니다. 응답은 신뢰하기 전에 Pydantic 스키마로 검증됩니다.
3. **Capture.** 각 입력은 fresh subprocess에서 CPU·메모리·파일·환경·네트워크 제한 안에서 실행됩니다. 반환값·예외·stdout/stderr이 캡처됩니다. v2.0.1부터 예외가 어느 단계(construction / post-init / 메서드)에서 발생했는지 정확히 분류합니다.
4. **Validate.** `coverage.py`가 line/branch 커버리지를 측정합니다. 임계값(기본 0.8) 미만이면 미커버 분기를 타겟팅한 추가 케이스를 LLM에 요청합니다.
5. **Emit.** 깔끔하게 리뷰 가능한 `pytest` 파일을 생성합니다. 메서드 모드에서는 동일 setup을 공유하는 케이스들이 같은 `@pytest.fixture`를 공유합니다.

---

## 가능한 것 vs 거부하는 것

Pinion은 솔직합니다. 잘못된 결과를 낼 위험이 있는 영역은 silent degrade하지 않고 **거부**합니다.

**현재 작동하는 기능 (v1 + v2.0)**

- ✅ Top-level pure 함수
- ✅ 일반 클래스 / `@dataclass` / `pydantic.BaseModel` 의 메서드
- ✅ 5개 LLM provider 환경변수 전환
- ✅ provider/모델별 truncate 자동 재시도
- ✅ 메서드 모드의 `@pytest.fixture` 공유
- ✅ macOS · Linux

**v1/v2.0이 의도적으로 거부하는 것**

- **Pure 함수만 기본 허용.** 파일·네트워크·DB·`subprocess`를 사용하는 함수는 거부됩니다. `--allow-impure`로 강제 허용 가능하지만 정확성 보장 X.
- **추상 베이스 클래스 / 메타클래스 / `__init_subclass__` 사용 클래스 거부.** 자동 인스턴스 생성이 안전하지 않기 때문.
- **JSON-호환 인자만 지원.** 생성자·메서드 호출 인자는 JSON 직렬화 가능 값이어야 합니다. 사용자 정의 클래스 인자는 v2.2 (mock adapter) 출시 후 정상 지원.
- **프로세스 단위 격리 sandbox이며 보안 경계가 아닙니다.** 검토하지 않은 코드에는 실행하지 마세요. 무한 루프나 우발적 IO는 막지만, 의도적 공격자는 방어 못합니다.
- **async 함수 미지원.** v2.1에서 추가 예정.
- **Windows는 best-effort.** `resource.setrlimit` 미작동.

이 경계는 [`docs/SPEC.md`](docs/SPEC.md) §10에 명시되어 있고 코드 자체에서 강제됩니다.

---

## LLM Provider

| Provider | `PINION_LLM_PROVIDER` | 기본 모델 | 비고 |
|---|---|---|---|
| Anthropic Claude (기본값) | `anthropic` | `claude-sonnet-4-5` | `ANTHROPIC_API_KEY` 필요 |
| OpenAI / ChatGPT | `openai` | `gpt-4o-mini` | `OPENAI_API_KEY` 필요 |
| Google Gemini | `gemini` | `gemini-2.5-flash` | `GEMINI_API_KEY` (또는 `GOOGLE_API_KEY`). 무료 티어: [aistudio.google.com/apikey](https://aistudio.google.com/apikey) |
| 로컬 Ollama | `ollama` | `qwen2.5-coder` | `PINION_OLLAMA_URL` (기본 `http://localhost:11434`) |
| 사내 LLM 게이트웨이 | `enterprise-gateway` | _(명시 필요)_ | OpenAI 호환 endpoint 가정 |

기본 모델은 `PINION_LLM_MODEL=<model-name>` 환경변수로 언제든 override 가능합니다.

### 사내 LLM 게이트웨이

`enterprise-gateway` 슬롯은 **사전 구성되어 있으나 기본값은 비활성**입니다. 사내 OpenAI 호환 게이트웨이를 쓰려면 다음 환경변수만 설정하세요:

```bash
export PINION_LLM_PROVIDER=enterprise-gateway
export PINION_LLM_MODEL=<게이트웨이 모델명>
export PINION_GATEWAY_URL=https://internal-llm.example.com/v1
export PINION_GATEWAY_API_KEY=<토큰>
```

코드 변경 불필요. `pinion-mcp`의 `health_check(probe=true)`로 연결 검증 가능합니다. 사내 게이트웨이가 OpenAI 호환이 아니면 `pinion/providers.py`에 얇은 어댑터만 추가하면 됩니다.

---

## 환경 변수

전체 목록은 [`docs/SPEC.md` §8](docs/SPEC.md). 자주 쓰는 항목만:

```bash
PINION_LLM_PROVIDER=anthropic            # anthropic | openai | gemini | ollama | enterprise-gateway
PINION_LLM_MODEL=claude-sonnet-4-5       # provider별 기본값 override
PINION_DEFAULT_THRESHOLD=0.8             # 커버리지 게이트
PINION_MAX_ROUNDS=3                      # 최대 LLM 재합성 라운드
PINION_SANDBOX_TIMEOUT=5.0               # 케이스당 초
PINION_SANDBOX_MEMORY_MB=256             # 케이스당 RLIMIT_AS
```

---

## Dogfooding

Pinion으로 Pinion 자체에 적용해 본 결과 — 발견된 한계 2건과 그로 인해 즉시 적용한 fix까지 — 전체 보고서: [`examples/dogfooding/README.md`](examples/dogfooding/README.md).

| 런 | 모드 | 대상 | 결과 |
|---|---|---|---|
| 1 | v1 (함수) | `pinion.providers.resolve_litellm_model` | 테스트는 통과했으나 typed-class 인자에 대한 **JSON-only 입력 한계** 노출 (v2.2 motivator) |
| 2 | v2 (메서드) | `examples.demo_legacy_class.Cart.total` | 1 LLM 라운드로 100% 커버리지 달성. 초기 6/8 통과 → v2.0 **setup vs method 예외 귀속 버그** 발견 → v2.0.1로 수정 (이제 8/8) |

또한 dogfooding 과정에서 `DEFAULT_MAX_TOKENS`를 4096 → 8192로 상향했습니다 (Gemini 응답 truncate 발생).

dogfooding의 핵심은 *"도구가 완벽하게 작동했다"* 가 아니라 *"도구가 작동했고, 어디서 작동 안 하는지 정확히 안다"* 입니다. 두 런 모두 Gemini 무료 티어로 비용 0원에 재현 가능합니다.

---

## 로드맵

**완료 (Shipped)**

- ✅ **v1** — top-level pure 함수, 5 LLM provider, MCP 서버, CLI, 데모, 단위 테스트 80개
- ✅ **v2.0** — 일반 클래스 / `@dataclass` / Pydantic 모델 메서드 지원, setup별 `@pytest.fixture` 공유, 신규 `characterize_method` MCP 도구 (총 110 테스트)
- ✅ **v2.0.1** — setup-phase vs method-phase 예외 귀속 분리 (총 112 테스트)

**다음 (설계 완료, 구현 대기)** — 자세한 설계는 [`docs/V2_ROADMAP.md`](docs/V2_ROADMAP.md)

- **v2.1** — `async def` 지원, 격리 event loop 모드
- **v2.2** — 사용자 정의 mock adapter (replay / stub / route 3가지) — IO-heavy 함수 정식 지원
- **v2.3** — `pinion diff orig.py --against new.py` golden-master diff 모드 (리팩토링 리뷰용)
- **v2.4** — source-hash 캐시로 변경 없는 함수는 LLM 재합성 skip

**더 멀리 (v3)**

- TypeScript (tree-sitter + vitest emitter)
- Java + JUnit emitter
- Property-based test 합성 (Hypothesis strategies)
- VS Code 익스텐션

---

## 기여

Pinion은 Apache 2.0 라이선스이고 기여를 환영합니다. 인터페이스를 변경하는 PR은 [`docs/SPEC.md`](docs/SPEC.md)의 설계 계약을 먼저 읽어주세요. 버그 수정·fixture 추가는 issue·PR 자유롭게 열어 주시면 됩니다.

---

## 라이선스

Apache License 2.0. 상세는 [LICENSE](LICENSE) 참고.
