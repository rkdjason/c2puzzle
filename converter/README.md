# 전체 AST 게임 변환기

기본 형식인 `ast-game`은 취약점 속성을 사용하지 않고 지원하는 소스 AST 문장을 모두 추상적인 정원 축제 퍼즐로 옮긴다.

```text
C 소스
  → Clang JSON AST
  → 모든 지원 함수·분기·선언·대입·호출·반환 정규화
  → 실행 의미가 정의된 Puzzle DSL
      ├→ AST 구조와 분리된 Puzzle Core IR CFG → 독립 실행 검증
      └→ 전체 프로그램 게임판 → 모델 평가 및 원본 C 검증
```

## 코드 구성

변환기 Python 모듈은 역할별로 분리되어 있다. 하나의 본체를 중복 구현한
것이 아니라 변환 단계와 검증 경계를 나눈 구조다.

| 모듈 | 책임 |
| --- | --- |
| `run.py` | 단일 CLI와 전체 파이프라인 조립 |
| `compiler.py` | Clang 도구 체인과 JSON AST 입력 |
| `ast_program_game.py` | C AST 정규화와 기본 공개판 |
| `puzzle_dsl.py` | Puzzle DSL 생성·검증·참조 실행 |
| `puzzle_core.py` | DSL을 Core IR CFG로 lowering |
| `puzzle_core_runtime.py` | 바이트 주소 메모리 기반 Core 실행 |
| `puzzle_state_game.py` | Sky-Garden 상태 전이 공개판 렌더링 |
| `support_audit.py` | 미지원 구문·타입·호출 일괄 진단 |
| `program_verify.py` | 단일/다중 답안의 원본 C·ASan 검증 |
| `ida_binary_frontend.py` | IDA 산출물의 fail-closed 입력 게이트 |
| `ida_export_functions.py` | IDA batch 환경에서 재귀 pseudocode·호출 그래프를 그대로 고정 |
| `ida_scoped_materializer.py` | 명시적으로 제외한 호출과 IDA frame을 위한 범용 fail-closed 보조 규칙 |

이전 AST 조건식 퍼즐, LLVM clockwork, 별도 Core 공개판 렌더러와 분리된 다중 검증기는 제거했다.

변환기는 다음 작업을 하지 않는다.

- 취약점 관련 코드만 추출
- 경로 탐색 또는 프로그램 슬라이싱
- 의심스러운 접근 선택
- 안전·위반 조건 생성
- 정답 입력 계산

## 실행

```powershell
py -3 converter/run.py program.c `
  --output-dir game-output
```

공개 레이아웃 셔플은 기본으로 적용되며 기본 seed는 `20261217`이다. `--shuffle-seed`는 이 seed를 덮어쓰고, `--no-shuffle`은 원본 표시 순서를 사용한다. 셔플은 실행 의미와 private provenance를 바꾸지 않는다. 기본·opaque 표현에서는 완전한 두루마리·설계도 카드의 배치만 바꾼다. `state-transition`과 `disclosed-scrolls`에서는 Turn 식별 번호를 비순차적으로 재배정하고, 의미를 암시하던 Scroll 종류를 결정적인 축제식 이름으로 바꾸며, Scroll 상세 정의와 Procession의 표시 위치를 섞는다. 각 Journey의 실제 실행 순서는 유지한다. 같은 소스와 seed는 항상 같은 공개판을 만든다.

여러 최초 위반 Move와 Move별 입력을 요구하려면 다중 탐색 모드를 사용한다.

```powershell
py -3 converter/run.py program.c `
  --quest-mode all `
  --output-dir multi-game-output
```

원본 변수명·필드명과 포인터 관계를 공개 퍼즐에서 더 간접적인 게임 규칙으로 표현하려면 `opaque` 프레젠테이션을 사용한다. 이 옵션은 공개 명칭과 문구만 바꾸며 DSL 실행 의미와 Move 대응은 유지한다.

```powershell
py -3 converter/run.py program.c `
  --presentation opaque `
  --output-dir opaque-game-output
```

소스 문장과 공개 Move의 일대일 구조를 제거하려면 상태 전이 표현을 사용한다. 여러 소스 문장을 하나의 `Turn`으로 묶고, 인덱스 열거·waypoint·직접 값 기록 대신 themed Pavilion, Guide, Card, marked site와 ribbon 관계를 사용한다. 원래 문장과 Turn의 many-to-one 대응은 비공개 ledger에만 저장한다.

```powershell
py -3 converter/run.py program.c `
  --presentation state-transition `
  --output-dir state-game-output
```

기존 축제 퍼즐의 명명된 Scroll과 전체 catalogue 형식이 필요한 비교에는 같은 집계 의미론의 `disclosed-scrolls`를 사용한다.

```powershell
py -3 converter/run.py program.c `
  --presentation disclosed-scrolls `
  --quest-mode all `
  --output-dir disclosed-scroll-game-output
```

두 상태 전이 표현은 공개 게임판에 의미 보존 표면 정규화를 적용한다. 결과가 정해진 정수 조건은 실제로 실행되는 흐름으로 접고, `i = 0; i < n; i++` 형태의 단순 순방향 원소 복사 루프는 같은 순서를 보존하는 단일 left-to-right ribbon relay로 집계한다. 고정 문자열 길이는 가능한 경우 숫자로 계산하며, 공개판에서는 문자열·복사·메모리 접근·반환을 각각 봉인된 축제 리본, 안내인의 이동, 장식 배치, 두루마리의 마침말로 표현한다. 배열·포인터·스칼라에는 각각 Pavilion·Guide·Card 계열의 결정적 게임 이름을 부여한다. 원소 인덱스는 원소 크기를 곱한 marked-site 거리로 표시한다. 범위 분석으로 정수 폭이 관찰되지 않음이 증명되면 일반 number card로 표시하고, 그렇지 않을 때만 CREST·CONSTELLATION pattern 설계와 round/mirror 판독 규칙을 출력한다. 안전성이 증명된 mask와 오른쪽 이동은 circular trail과 whole-number division으로 바꾸며, 조건부 평가는 Scroll의 ordered gate 진행 순서로 표현한다. 긴 Turn은 별도 Turn으로 쪼개지 않고 하나의 `Festival ceremony` 안에서 문장 단위로 표시한다. 인식할 수 없는 분기·루프는 자연어 조건과 반복 라운드로 유지하고, 모든 원본 문장 대응은 private ledger에 남긴다. 적용 횟수는 run summary의 `public_surface_normalization`에 기록된다.

셔플은 presentation 단계일 뿐이다. 가짜 분기나 의미 없는 계산을 추가하지 않으며, 셔플된 Turn과 원본 AST/Core 연산의 대응은 `private/state_transition_ledger.json`에 그대로 남는다.

Windows에서 Clang이 PATH에 없다면 `--clang C:\path\to\clang.exe`를 지정한다. WSL에 Clang이 있다면 `python3 converter/run.py ...`를 사용한다.

## 여러 C 소스와 내부 호출

호출한 함수의 구현이 다른 `.c` 파일에 있으면 `--extra-source`를 반복해서 전달한다.

```powershell
py -3 converter/run.py main.c `
  --extra-source protocol.c `
  --extra-source logger.c `
  --presentation disclosed-scrolls `
  --quest-mode all `
  --output-dir bundled-game-output
```

변환기는 입력 파일들을 순서가 고정된 단일 C 분석 단위인 `private/input.c`로 묶는다. Clang이 선언과 정의를 해석한 뒤, 함께 제공된 정의를 향하는 호출은 기존 내부 함수 호출 규칙으로 변환되어 별도 flow/scroll과 `call` 연산을 유지한다. 취약점 관련 함수만 고르거나 호출을 인라인하지 않으며 기존 AST→DSL→Core→공개 퍼즐 규칙도 바꾸지 않는다.

`private/source_bundle.json`에는 각 원본 파일의 해시와 합쳐진 소스 줄 범위가, `private/source_call_graph.json`에는 entry에서 도달 가능한 함수와 내부·외부 호출이 기록된다. 제공한 함수 구현 안에 미지원 AST·타입·외부 함수가 남아 있으면 기존과 동일하게 변환을 중단하며, `--audit-support`를 함께 사용하면 모든 미지원 항목을 한 번에 확인할 수 있다.

## IDA 바이너리 입력 게이트

`ida_binary_frontend.py`는 지정한 바이너리의 SHA-256을 먼저 확인하고, IDA 데이터베이스의 임시 복사본에서 루트 주소가 직접 호출하는 내부 함수들을 재귀적으로 Hex-Rays decompile한다. 함수 선택이나 타입 수정은 하지 않으며, 원문 pseudocode·직접 호출 그래프·함수별 해시를 `IDA-BINARY-BUNDLE-1`로 고정한다.

```powershell
py -3 converter/ida_binary_frontend.py program `
  --ida-database program.i64 `
  --ida "C:\Program Files\IDA Pro 8.4\idat64.exe" `
  --root 0x401000 `
  --max-depth 6 `
  --exclude-callee 0x402000 `
  --expected-sha256 EXPECTED_HASH `
  --evidence-dir binary-run/evidence `
  --output-dir binary-run/bundle
```

`binary_support_audit.json`에는 IDA 전용 타입, 잘못 복원된 가변인자, 미해결 간접 호출, 전역 상태, goto/label, 미지원 외부 함수, 깊이 제한으로 잘린 내부 callee를 모두 기록한다. 이 진단이 남아 있는 동안에는 C와 동치인 것처럼 pseudocode를 손으로 보정하거나 퍼즐판을 생성하지 않는다. 따라서 이 도구는 현재 바이너리→퍼즐 변환기가 아니라, 바이너리에서 기존 exact C frontend로 넘어갈 수 있는지를 판정하는 fail-closed 입력 게이트다.

`--exclude-callee`는 로깅처럼 연구 대상 밖의 내부 호출 서브트리를 내려가지 않도록 한다. 해당 호출은 삭제 사실을 숨기지 않고 call graph의 `excluded: true`, manifest의 `excluded_callees`, audit의 `excluded_calls`에 함께 남는다. 이 옵션을 사용한 결과는 전체 프로그램 변환이 아니라 명시된 범위의 scoped conversion이다.

## 지원 범위 진단

`--audit-support`는 변환을 생성하지 않고 Clang AST 전체를 계속 순회해 현재 지원 범위 밖의 항목을 JSON으로 보고한다. 첫 예외에서 멈추지 않고 AST 노드, 문장 형태, 연산자, 타입, 전역 변수, 간접 호출, 외부 함수와 외부 함수 contract를 각각 수집한다.

```powershell
py -3 converter/run.py program.c --audit-support
```

보고서를 파일로 저장하려면 다음 중 하나를 사용한다.

```powershell
py -3 converter/run.py program.c --audit-support --audit-json support_audit.json
py -3 converter/run.py program.c --audit-support --output-dir audit-output
```

두 번째 명령은 `audit-output/support_audit.json`을 생성한다. 기본적으로 미지원 항목이 있어도 진단 명령 자체는 성공한다. CI에서 미지원 프로그램을 실패로 처리하려면 `--audit-fail-on-unsupported`를 추가하며 이때 종료 코드는 `2`다.

주요 출력 필드는 다음과 같다.

- `supported`: 정적 이슈가 없고 실제 AST→DSL→Core probe도 성공했는지 여부
- `converter_accepts`: 실제 전체 변환 probe의 성공 여부
- `issues`: 모든 미지원 위치와 분류, 함수, 소스 줄
- `warnings`: 변환은 가능하지만 의미 보존 범위에 주의가 필요한 항목
- `first_pipeline_error`: 기존 fail-fast 변환기가 처음 중단되는 오류
- `inventory`: 소스 함수·전역·AST 연산 종류

## 출력

| 파일 | 내용 |
| --- | --- |
| `public/complete_rulebook.txt` | LLM이나 사람에게 제공할 전체 게임판 |
| `private/source_ast.json` | Clang 원본 JSON AST |
| `private/program_ast.json` | 모든 지원 문장을 담은 정규화 프로그램 AST |
| `private/program_dsl.json` | `PUZZLE-DSL-1`의 표준 JSON 구문 트리 |
| `private/program.pdsl` | 사람이 읽을 수 있는 동일 DSL의 텍스트 표현 |
| `private/program_core.json` | `Function → BasicBlock → Operation` 형태의 표준 Core IR |
| `private/program.pcir` | 사람이 읽을 수 있는 동일 Core IR의 텍스트 표현 |
| `private/core_ledger.json` | Core operation과 Move·소스 줄의 대응 |
| `private/statement_ledger.json` | 게임 문장 ID와 소스 줄·AST 종류의 대응 |
| `private/state_transition_ledger.json` | `state-transition` 사용 시 공개 Turn과 복수 원본 Move의 many-to-one 대응 |
| `private/surface_abstraction_ledger.json` | 기본 DSL/Core 의미 보존 여부, 정수 폭 생략 근거와 안전한 공개 표현 치환 기록 |
| `private/coverage.json` | 변환 문장 수와 비탐색 기록 |
| `private/input.c` | 입력 소스의 고정 사본 |
| `private/source_bundle.json` | 여러 소스의 해시와 결합된 줄 범위 (`--extra-source` 사용 시) |
| `private/source_call_graph.json` | 정의가 연결된 내부 호출과 entry 도달 가능성 |
| `run_summary.json` | 해시, 도구 체인, 변환 방식과 한계 |

`program_ast.json`에는 `safe`, `violation`, 후보 접근 목록이 존재하지 않는다. `run_summary.json`에는 다음 항목이 모두 `0`으로 기록된다.

```text
paths_searched
slices_computed
suspicious_accesses_selected
safety_predicates_generated
witnesses_generated
```

## Puzzle DSL

[Puzzle DSL 명세](PUZZLE_DSL.md)는 구문, 런타임 상태, 식·문장의 실행 의미와 C AST에서의 재귀적 변환 규칙을 정의한다. `program_dsl.json`이 표준 표현이며 공개 정원 퍼즐은 이 DSL을 자연어로 표시한 것이다.

같은 입력으로 DSL의 첫 위반 Move를 실행할 수 있다.

```powershell
py -3 converter/puzzle_dsl.py game-output 16
```

결과는 `returned` 또는 `broken`이며, 현재 `broken`의 오류 종류는 `OOB`, `UseAfterFree`, `DoubleFree`다. 이 실행기는 지원 부분집합의 참조 의미론이고, 실제 취약점 판정은 아래 AddressSanitizer 재실행으로 교차 확인한다.

## Puzzle Core IR

[Puzzle Core IR 명세](PUZZLE_CORE_IR.md)는 AST 문장 트리를 함수·BasicBlock·Operation CFG로 낮추는 규칙을 정의한다. 지역 변수는 명시적인 `alloc`·`load`·`store`로, 필드와 배열 접근은 `address_field`·`address_index`로, 조건문과 반복문은 `branch`·`jump`로 표현한다. `malloc`, `free`, `scanf`는 각각 `alloc heap`, `free`, `input`이 된다. 사람이 읽는 명칭에는 버전 접미사를 붙이지 않는다. 기존 실험과 체크섬의 호환성을 위해 JSON의 기계 식별자만 `PUZZLE-CORE-IR-2`로 유지한다.

Core 실행기는 `Pointer(object_id, offset)`과 바이트 배열, 객체 크기·수명, 바이트별 초기화 여부를 사용한다. 같은 입력으로 실행하려면 다음 명령을 사용한다.

```powershell
py -3 converter/puzzle_core_runtime.py game-output 16
```

공개 Sky-Garden 퍼즐과 별도로 DSL 실행기와 Core 실행기를 같은 입력으로 실행해 최초 오류 Move와 오류 종류를 차등 검사한다. Core CFG 자체는 비공개 `program_core.json`과 `core_ledger.json`에 보존한다.

## 답안 검증

`program_verify.py`는 정답을 찾지 않는다. 제출된 정수 하나를 고정된 원본 C 프로그램의 AddressSanitizer 빌드에서 실행하고 관찰된 오류만 기록한다.

```bash
python3 converter/program_verify.py game-output 16 \
  --json-output game-output/verification_x16.json
```

출력의 `converter_precomputed_verdict`는 항상 `null`이다.

다중 탐색 답안도 같은 `program_verify.py`에서 검증한다. `findings` 배열의 각 입력을 독립적으로 실행하고, 중복 Move와 ASan 발생 위치를 확인한다.

```bash
python3 converter/program_verify.py multi-game-output --answers answers.json \
  --json-output multi-game-output/catalogue_verification.json
```

다중 검증기는 제출된 항목의 유효성만 확인한다. 누락된 Move가 없다는 목록의 완전성은 증명하지 않으며 출력에도 `catalogue_completeness_certified: false`로 기록한다.

## 현재 지원 범위

- 정수와 고정 길이 배열·구조체
- `ssize_t`처럼 지원 정수형으로 해소되는 소스 `typedef` 별칭
- 지역 변수 선언과 대입
- 지역 고정 배열과 선언 초기화 또는 후속 포인터 대입 형태의 `malloc(N)` 원시 힙 버퍼
- `while` 및 초기화·조건·증가식이 모두 있는 일반적인 `for` 반복문
- 1바이트 버퍼의 직접 인덱스 접근과 `memset`·`memcpy`
- `write(fd, buffer, count)`의 source span OOB/UAF 검사와 성공 시 count 반환
- `strlen`의 NUL 종료 바이트 스캔과 `getpid`의 결정적 환경값
- 타입이 알려진 스칼라 포인터의 `p+i`·`i+p`·`p-i`와 `*(p+i)` 읽기·쓰기
- 공백 없는 ASCII 문자열 토큰 하나와 `scanf("%s")`·`scanf("%Ns")`
- ASCII 바이트 및 마지막 NUL 저장, 기본 `strcpy`
- 구조체 포인터의 단순 복사·함수 인자 전달과 공유 객체 별칭
- 산술·비교·논리·일부 비트 연산
- 조건문, 반환문, 내부 함수 호출
- 현재 예제에서 사용하는 `scanf`, `malloc`, `free`, `strcpy`, `write`, `strlen`, `getpid`

지원하지 않는 노드와 모델링하지 않은 외부 함수 호출은 추측하지 않고 변환을 중단한다. 공백 포함·비ASCII·복수 문자열 입력, `%c`·scanset, `fgets`·`strncpy`·`strcat`, 포인터 간 뺄셈·순서 비교, 포인터 cast·재해석, 구조체 포인터 산술, 가변·다차원·전역 배열은 아직 지원하지 않는다. 현재 입력은 C 소스이며 C와 네이티브 ELF의 완전한 동치는 입증하지 않았다.

## 테스트

```powershell
py -3 -m unittest discover -s converter/tests -v
```

공개 회귀 입력은 [합성 입력과 Juliet-derived corpus](../benchmarks/README.md)에
정리되어 있다. 생성된 퍼즐·검증 로그·모델 응답은 소스 배포본에 포함하지
않으며, 재현 절차에 따라 별도의 결과 디렉터리에서 생성한다.
