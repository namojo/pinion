# Pinion 사용자 매뉴얼 (한국어)

> **Pinion이 무엇인가요?**
> 테스트가 없는 오래된 Python 함수·클래스 메서드에 대해, AI가 입력 케이스를 자동 합성하고 격리된 환경에서 실행한 결과를 **회귀 테스트(Pytest 파일)로 자동 생성해 주는 도구**입니다.
>
> 한 줄로 말하면 — *"리팩토링하기 전에, AI가 안전망(회귀 테스트)을 깔아줍니다."*

이 매뉴얼은 처음 사용하시는 분을 위한 안내서입니다. 파이썬과 터미널을 어느 정도 다룰 수 있다면 따라 하실 수 있습니다.

🇬🇧 [English User Guide is here →](USER_GUIDE.md)

---

## 목차

1. [Pinion이 해결하는 문제](#1-pinion이-해결하는-문제)
2. [설치하기](#2-설치하기)
3. [API 키 발급받기 (3가지 중 택1)](#3-api-키-발급받기-3가지-중-택1)
4. [LLM 선택 — 환경변수 설정](#4-llm-선택--환경변수-설정)
5. [첫 사용 — 1분 데모](#5-첫-사용--1분-데모)
6. [실제 함수에 적용하기 (v1)](#6-실제-함수에-적용하기-v1)
7. [클래스 메서드에 적용하기 (v2.0)](#7-클래스-메서드에-적용하기-v20)
8. [MCP 서버로 사용하기 (Claude/Cursor/IDE)](#8-mcp-서버로-사용하기-claudecursoride)
9. [자주 묻는 질문 (FAQ)](#9-자주-묻는-질문-faq)
10. [문제 해결 (Troubleshooting)](#10-문제-해결-troubleshooting)

---

## 1. Pinion이 해결하는 문제

회사에 **테스트가 없는 오래된 코드**가 있다고 해 봅시다. 손대고 싶지만 두렵습니다.

- 리팩토링하려면 → 테스트가 있어야 안전합니다.
- 테스트를 쓰려면 → 코드를 이해해야 합니다.
- 코드를 이해하려면 → 결국 손대 봐야 합니다.

이 닭-달걀 문제 때문에 많은 팀이 몇 년씩 손을 못 댑니다.

**Pinion은 이 출발점을 자동화합니다.** 함수를 가리키면:

1. AI가 코드를 읽고 — *"이 함수는 어떤 입력에서 무엇을 하나"*를 추론합니다.
2. 다양한 입력을 만들어 격리된 환경에서 실행합니다.
3. 실제로 나온 결과(반환값·예외·stdout)를 그대로 **회귀 테스트 파일로 고정합니다**.
4. 이후 코드를 리팩토링했을 때 이 테스트가 깨지면 동작이 바뀐 것이라 즉시 알 수 있습니다.

---

## 2. 설치하기

### 필요한 것

- Python 3.11 이상
- macOS 또는 Linux (Windows는 best-effort 지원)
- LLM API 키 1개 (다음 섹션 참고)

### 설치 명령

```bash
# 1) 가상환경 만들기 (권장)
python3 -m venv .venv
source .venv/bin/activate     # Windows: .venv\Scripts\activate

# 2) Pinion 설치
pip install pinion-mcp

# 3) 설치 확인
pinion --version
pinion --help
```

> 💡 PyPI 등재 전에는 GitHub에서 직접 설치합니다:
> ```bash
> git clone https://github.com/namojo/pinion.git
> cd pinion
> pip install -e .
> ```

---

## 3. API 키 발급받기 (3가지 중 택1)

Pinion은 **5개 LLM provider**를 지원하며, 그 중 외부 API 3종(Anthropic / OpenAI / Gemini)을 한국 사용자가 가장 많이 씁니다. 이미 갖고 계신 것이 있으면 그대로 쓰시고, 처음이라면 **Gemini 무료 티어**를 추천합니다.

### (a) Anthropic Claude

- 발급 페이지: https://console.anthropic.com/
- 무료 크레딧: 신규 계정 $5 (변동 가능)
- 키 형식: `sk-ant-...`로 시작
- 추천 이유: Pinion 기본값. 복잡한 함수에서 가장 정확한 입력 추론.

### (b) OpenAI / ChatGPT

- 발급 페이지: https://platform.openai.com/api-keys
- 무료 크레딧: 사용 가능 (변동)
- 키 형식: `sk-...`로 시작
- 추천 이유: ChatGPT 사용자라면 같은 계정으로 이용 가능.

### (c) Google Gemini ⭐️ 무료 티어 추천

- 발급 페이지: https://aistudio.google.com/apikey
- 무료 티어: 분당 15회 / 일 1,500회 (`gemini-2.5-flash`)
- 키 형식: `AIza...`로 시작
- 추천 이유: **돈을 한 푼도 안 내고 시작 가능**. 가장 빠른 응답.

> 🔒 **API 키 보관 주의**: 발급받은 키는 비밀번호처럼 다루세요. GitHub에 절대 푸시하지 마시고, `.env` 파일에 보관하시거나 환경변수로 export하세요.

---

## 4. LLM 선택 — 환경변수 설정

발급받은 키를 환경변수로 등록합니다. 터미널에서 다음 중 **하나만** 실행하세요:

### Anthropic Claude를 쓰는 경우 (기본값)

```bash
export ANTHROPIC_API_KEY="sk-ant-여기에-키-붙이기"
# PINION_LLM_PROVIDER는 설정 안 해도 됩니다 (기본이 anthropic)
```

### OpenAI / ChatGPT를 쓰는 경우

```bash
export PINION_LLM_PROVIDER=openai
export OPENAI_API_KEY="sk-여기에-키-붙이기"
```

### Google Gemini를 쓰는 경우 (무료 추천)

```bash
export PINION_LLM_PROVIDER=gemini
export GEMINI_API_KEY="AIza-여기에-키-붙이기"
```

### 그 외 옵션

```bash
# 로컬 Ollama (오프라인)
export PINION_LLM_PROVIDER=ollama
# 사내 LLM 게이트웨이 (OpenAI 호환 — 정책 활성화 시)
export PINION_LLM_PROVIDER=enterprise-gateway
export PINION_LLM_MODEL="<게이트웨이 모델명>"
export PINION_GATEWAY_URL="https://internal-llm.example.com/v1"
export PINION_GATEWAY_API_KEY="<토큰>"
```

### 설정 확인

```bash
pinion-mcp --help    # 명령어가 떴으면 설치 OK
```

> 💡 매번 터미널을 새로 열 때마다 키를 export하기 번거롭다면, `~/.zshrc` 또는 `~/.bashrc` 파일 끝에 위 export 명령을 추가하세요.

---

## 5. 첫 사용 — 1분 데모

설치가 잘 됐는지 확인하기 위해, 리포지토리에 들어 있는 데모를 돌려 봅니다.

```bash
# Pinion 리포지토리 안에서
cd pinion
bash examples/demo_run.sh
```

API 키가 설정되어 있으면 실제 LLM이 호출되고, 없으면 가짜 LLM(mock)으로 회로만 검증합니다. 어느 쪽이든 **8개 정도의 테스트 케이스가 합성되고 모두 PASS**하는 것을 보실 수 있습니다.

출력 예시:

```
==== Pinion demo ====
[1/5] Profiling slugify...
[2/5] Synthesizing 8 input cases via LLM...
[3/5] Executing in sandbox...
[4/5] Measuring coverage... (line 100%, branch 87%)
[5/5] Emitting pytest file → examples/test_slugify_pinned.py
====================
Result: 8/8 cases captured, coverage sufficient. Done in ~3s.

$ pytest examples/test_slugify_pinned.py
========================== 8 passed in 0.05s ==========================
```

**잘 돌아갔다면 Pinion이 정상 동작하는 것입니다.** 🎉

---

## 6. 실제 함수에 적용하기 (v1)

### 가장 간단한 사용법

```bash
pinion characterize <파이썬-파일> --function <함수-이름> --out <저장할-테스트-파일>
```

### 예시 1 — 단일 함수

`legacy/payment.py`에 다음 함수가 있다고 합시다:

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

이 함수에 회귀 테스트를 자동 생성하려면:

```bash
pinion characterize legacy/payment.py \
  --function calculate_discount \
  --out tests/test_payment_pinned.py
```

실행이 끝나면 `tests/test_payment_pinned.py` 파일이 생기고, 그 안에는 4가지 tier에 대한 파라미터화된 pytest 케이스가 들어 있습니다.

```bash
pytest tests/test_payment_pinned.py
# ========================= 4 passed in 0.03s =========================
```

### 예시 2 — 모듈 전체

함수 이름을 지정하지 않으면, 모듈의 **모든 pure 함수**에 대해 테스트가 생성됩니다:

```bash
pinion characterize legacy/payment.py --out tests/test_payment_pinned.py
```

### 자주 쓰는 옵션

| 옵션 | 의미 | 기본값 |
|---|---|---|
| `--function NAME` | 특정 함수만 처리 | (전체) |
| `--out PATH` | 결과 파일 경로 | `<input>_pinned.py` |
| `--coverage-threshold 0.8` | 커버리지 임계값 (0~1) | 0.8 |
| `--max-cases 10` | LLM이 만들 입력 최대 개수 | 10 |
| `--max-rounds 3` | 커버리지 부족 시 재합성 라운드 | 3 |
| `--allow-impure` | 외부 IO 있는 함수도 허용 (권장 ✕) | off |

---

## 7. 클래스 메서드에 적용하기 (v2.0)

v2.0부터는 함수뿐 아니라 **클래스 메서드**에도 회귀 테스트를 자동 생성할 수 있습니다. AI가 다음을 자동으로 처리합니다:

1. 클래스 인스턴스를 적절한 생성자 인자로 만들고
2. 필요한 사전 호출(`add_item`, `configure` 등)을 순서대로 실행한 후
3. 타겟 메서드를 호출해 동작을 캡처합니다.

### 가장 간단한 사용법

```bash
pinion characterize <파이썬-파일> --class <클래스-이름> --method <메서드-이름> --out <테스트-파일>
```

### 예시 — Cart 클래스의 total() 메서드

`shop/cart.py`에 다음 클래스가 있다고 합시다:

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

이 클래스의 `total()` 메서드에 대한 회귀 테스트를 생성하려면:

```bash
pinion characterize shop/cart.py \
  --class Cart --method total \
  --out tests/test_cart_total_pinned.py
```

생성되는 테스트 파일은 다음처럼 `@pytest.fixture`로 인스턴스 setup을 공유합니다:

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

### 클래스 전체 메서드 한 번에 처리

`--method`를 생략하면 해당 클래스의 모든 public 메서드가 처리됩니다:

```bash
pinion characterize shop/cart.py --class Cart --out tests/test_cart_pinned.py
```

### 옵션 추가 (v2.0)

| 옵션 | 의미 | 기본값 |
|---|---|---|
| `--class CLASS` | 클래스 지정 (메서드 모드 활성화) | (없음) |
| `--method METHOD` | 메서드 지정. 생략 시 모든 public 메서드 | (없음) |
| `--allow-stateful` | 인스턴스 상태를 변경하는 메서드 허용 (기본 거부) | off |

### v2.0이 거부하는 클래스

다음은 `AnalyzerError`로 거부됩니다 (잘못된 테스트가 만들어지지 않도록):

- **추상 베이스 클래스 (`ABC`)** — 인스턴스 생성 자체가 불가
- **메타클래스를 사용하는 클래스** — `__new__`가 복잡하면 안전성 미보장
- **`__init_subclass__`를 정의한 클래스** — 상속 체인 부수효과 위험
- **`__init__`이 IO/네트워크/DB를 호출하는 클래스** — `--allow-impure` 필요

### 알려진 한계

- **JSON-호환 인자만 지원**: 생성자나 사전 호출 인자는 JSON으로 직렬화 가능한 값(`str`, `int`, `float`, `bool`, `list`, `dict`)이어야 합니다. 사용자 정의 클래스를 인자로 받는 메서드는 v2.2 mock adapter 출시 후 본격 지원될 예정입니다.
- **상속 메서드는 직접 노출 안 됨**: 부모 클래스의 헬퍼는 LLM에게 `post_init_calls` 후보로 제시되지 않습니다. 필요하면 `--include-inherited` (v2.1+ 예정).

### v2.0.1에서 고쳐진 것 (2026-05-06)

dogfooding 도중 발견된 emitter 버그를 수정했습니다. **setup 단계에서 발생한 예외**(예: `apply_discount(1.1)` 같은 잘못된 사전 호출)가 fixture 안에서 raise되어 테스트가 fixture-error로 죽던 문제를 해결했습니다. 이제 setup 단계 예외는 별도의 인라인 테스트로 emit되어 `pytest.raises`로 정확히 어느 호출이 raise하는지 검증합니다.

---

## 8. MCP 서버로 사용하기 (Claude/Cursor/IDE)

Pinion은 stdio **MCP(Model Context Protocol) 서버**로 동작합니다. **MCP는 공개 표준 프로토콜이라 Claude 전용이 아닙니다** — 아래 IDE/CLI 모두에서 동일하게 동작합니다.

### MCP 호환 클라이언트별 등록 방법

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

핵심은 **transport=stdio** 표준이라 페이로드 구조는 동일하고, 클라이언트별로 설정 파일 위치만 다릅니다.

### 등록 후엔 자연어로 호출

> 💬 *"legacy/payment.py의 calculate_discount 함수에 대해 pinion으로 회귀 테스트를 만들어서 tests 폴더에 저장해줘."*

클라이언트가 알아서 Pinion의 `characterize_function` 도구를 호출합니다.

### Pinion이 제공하는 MCP 도구 4가지

| 도구 이름 | 무엇을 하는가 |
|---|---|
| `characterize_function` | 함수 1개에 대한 회귀 테스트 생성 (v1) |
| `characterize_method` | 클래스 메서드 1개에 대한 회귀 테스트 생성 (**v2.0 신규**) |
| `characterize_module` | 모듈 전체(모든 pure 함수)에 대한 회귀 테스트 생성 |
| `health_check` | LLM provider 설정·연결 상태 확인 (기본값은 네트워크 콜 안 함) |

---

## 9. 자주 묻는 질문 (FAQ)

### Q1. AI가 만든 테스트를 그대로 믿어도 되나요?

**아니요. Pinion은 "현재 동작을 테스트로 고정"할 뿐입니다.** 함수가 원래 버그였다면 그 버그도 그대로 고정됩니다. Pinion은 *"리팩토링 후에도 동작이 같은지"*를 보장할 뿐, *"원래 동작이 옳은지"*는 사람이 확인해야 합니다.

리팩토링 안전망이지, 사양 검증 도구가 아닙니다.

### Q2. 클래스 메서드도 되나요?

**v2.0부터 지원합니다.** `--class` `--method` 옵션을 사용하세요. 자세한 내용은 [§7 클래스 메서드에 적용하기](#7-클래스-메서드에-적용하기-v20) 참고. 단, 생성자/사전 호출 인자는 JSON-호환 값(str/int/float/bool/list/dict)이어야 합니다 — 사용자 정의 클래스 인자는 v2.2 mock adapter 후 본격 지원 예정.

### Q3. 외부 API를 호출하는 함수는 어떻게 하나요?

**Pinion은 기본적으로 거부합니다 (impure 함수 차단).** 이유: 격리되지 않은 IO는 위험합니다.

해결책:
- `--allow-impure` 플래그로 강제 허용 (단, 정확성 보장 X)
- 또는 함수를 분리하여 pure 부분만 회귀 테스트 생성 (권장)
- v2.2 mock adapter 출시 시 정상 지원 예정

### Q4. 무료로 쓸 수 있나요?

**네, Gemini 무료 티어로 가능합니다.** 일 1,500회 호출 한도가 있습니다. 보통 함수 1개당 1~3 LLM 호출이라 하루 500개 이상의 함수에 대해 회귀 테스트를 생성할 수 있습니다.

### Q5. 사내 보안 정책상 외부 API를 못 쓰는데요?

세 가지 방법이 있습니다:

1. **로컬 Ollama**: `PINION_LLM_PROVIDER=ollama` (느리지만 외부 송신 0).
2. **사내 LLM 게이트웨이**: `PINION_LLM_PROVIDER=enterprise-gateway` (사내 정책상 활성화 시점에 환경변수만 설정하면 즉시 동작).
3. **외부 API 정책 통과 시점까지 대기**: Pinion 자체는 코드 분석·실행만 하고, LLM 호출 부분만 끄도록 우회는 어렵습니다 (LLM이 핵심이라).

### Q6. Pinion을 회사에서 쓰면 다른 사람들도 같이 쓸 수 있나요?

네. 생성된 `test_*.py` 파일은 **표준 pytest 파일**이라 어디서든 실행됩니다. CI 파이프라인에 그대로 올리세요. 테스트 생성 자체는 LLM 키 있는 사람만 하면 되고, 실행은 누구나 가능합니다.

### Q7. 비용이 얼마나 드나요?

| Provider | 함수 1개당 | 함수 100개당 |
|---|---|---|
| Gemini 2.5 Flash | 무료 (한도 내) | 무료 (한도 내) |
| Claude Sonnet 4.5 | 약 $0.005 | 약 $0.50 |
| GPT-4o-mini | 약 $0.001 | 약 $0.10 |

(LLM 1~3회 호출, 입력 ~3KB·출력 ~2KB 가정)

---

## 10. 문제 해결 (Troubleshooting)

### "Missing ANTHROPIC_API_KEY" 에러

```bash
echo $ANTHROPIC_API_KEY    # 비어 있으면 환경변수가 안 잡힌 것
export ANTHROPIC_API_KEY="sk-ant-..."
```

### "Function 'foo' not found" 에러

- 함수 이름 오타 확인
- 클래스 안의 메서드면 `--class CLASSNAME --method foo` 사용 (v2.0+, Q2 참고)
- async 함수는 v2.1에서 지원 예정 (현재는 미지원)

### "Sandbox timeout" 에러

함수 안에 무한 루프나 매우 느린 코드가 있을 가능성. 옵션으로 timeout 늘릴 수 있습니다:

```bash
export PINION_SANDBOX_TIMEOUT=30      # 초
pinion characterize ...
```

### "Coverage insufficient after 3 rounds" 경고

LLM이 모든 분기를 커버하는 입력을 만들어내지 못한 경우. 그래도 지금까지 합성된 케이스로 테스트는 생성됩니다. 다음을 시도해 보세요:

```bash
pinion characterize ... --max-cases 20 --max-rounds 5
# 또는 더 똑똑한 모델 사용
export PINION_LLM_MODEL=claude-sonnet-4-5    # Anthropic의 더 똑똑한 모델
```

### LLM이 이상한 입력을 만들어요

`--temperature` 환경변수로 무작위성을 조절할 수 있습니다:

```bash
export PINION_LLM_TEMPERATURE=0.0      # 결정론적 (반복 가능)
export PINION_LLM_TEMPERATURE=0.7      # 창의적 (다양한 케이스)
```

### "unterminated JSON object in LLM response" 경고

LLM이 출력 토큰 한도에 걸려 응답이 잘린 경우입니다. Pinion은 자동으로 1회 재시도합니다.

- 기본 출력 토큰 한도는 `8192` (v2.0.1부터, 이전엔 4096)
- 재시도가 계속 실패하면 더 큰 모델로 변경하거나 `--max-cases`를 줄이세요:
  ```bash
  pinion characterize ... --max-cases 5
  export PINION_LLM_MODEL=claude-sonnet-4-5
  ```

### 사내 코드 (relative imports) 회귀 테스트 생성 시 ImportError

```
ImportError: attempted relative import with no known parent package
```

Pinion은 현재 패키지 안의 모듈(`from .x import y`)을 직접 처리할 수 없습니다 (v2.4 패키지 인식 로더에서 해결 예정).

**우회법:** 대상 함수를 standalone 파일로 추출하세요. 예시는 [`examples/dogfooding/pinion_resolve_extracted.py`](../examples/dogfooding/pinion_resolve_extracted.py) 참고.

---

## 더 알아보기

- 영문 README: [`README.md`](../README.md) | 영문 사용 매뉴얼: [`USER_GUIDE.md`](USER_GUIDE.md)
- 한국어 README: [`README_kr.md`](../README_kr.md)
- 상세 설계 문서: [`SPEC.md`](SPEC.md) (영문)
- 차기 로드맵: [`V2_ROADMAP.md`](V2_ROADMAP.md) (영문)
- 데모 결과 예시: [`../examples/demo_output.md`](../examples/demo_output.md)
- Pinion 자체에 적용한 dogfooding 보고서: [`../examples/dogfooding/README.md`](../examples/dogfooding/README.md)
- 이슈/문의: https://github.com/namojo/pinion/issues

---

## 한 줄 요약

> **API 키 1개 + 함수 1개 + 명령어 1줄 = 회귀 테스트 pytest 파일 1개.**
> 그 다음, 안심하고 리팩토링하세요.
