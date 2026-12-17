# Puzzle Core IR

Puzzle Core IR는 Puzzle DSL의 재귀적 문장 구조와 바이트 단위 실행 구조를 분리하기 위한 백엔드 중립 중간 표현이다.

```text
Puzzle DSL ─┬─> Puzzle Core IR ─> byte-memory executor
            └─> natural-language puzzle ─> model evaluation
```

현재 구현은 `PUZZLE-DSL-1`을 Core IR로 낮추고 JSON 검증·텍스트 출력·소스 대응표를 생성한다. `puzzle_core_runtime.py`가 Core CFG를 구체 실행하며, 별도의 중립 모자이크 게임판도 생성한다. 기존 DSL 실행기는 차등 검사를 위한 독립 참조 의미론으로 유지한다.

표준 표현은 `private/program_core.json`, 사람이 읽는 표현은 `private/program.pcir`이다.
사람이 읽는 명칭에는 버전 접미사를 붙이지 않는다. JSON의
`PUZZLE-CORE-IR-2` 식별자는 기존 실험 산출물과 체크섬을 재작성하지 않기
위해 유지하는 on-disk schema 식별자이며, 별도의 공개된 “v1” 규격을
전제하지 않는다.

## 1. 프로그램 구조

```text
Program  ::= records, globals, Function*, entry
Function ::= name, parameters, return_type, entry, BasicBlock+
BasicBlock ::= id, Operation*, Terminator
```

함수 본문에는 `if`, `while`, `for`와 같은 AST 문장 트리가 없다. 모든 제어 흐름은 BasicBlock 사이의 `branch`와 `jump`로 표현한다. 각 블록은 정확히 하나의 terminator로 끝난다.

Core 상태는 다음 형태로 실행된다.

```text
CoreState = (function, block, operation-index, frames, memory, streams, status)
```

구체 메모리는 다음과 같다.

```text
Pointer      = (object_id, byte_offset)
MemoryObject = (size, storage, alive, bytes[size], initialized[size], pointer_cells)
```

각 객체는 정확히 `size`개의 바이트와 바이트별 초기화 여부를 가진다. `Pointer` 복사는 객체를 복사하지 않고 동일한 `object_id`와 `byte_offset`을 보존한다. 포인터값을 지역 슬롯에 저장할 때는 8바이트 표현과 provenance tag를 함께 기록하므로 다시 읽어도 같은 객체와 offset을 가리킨다.

`source` 필드는 `Move`, 원본 문장 ID, 소스 줄, AST 종류를 보존하지만 실행 순서를 결정하지 않는다. 실행 순서는 오직 CFG가 결정한다.

## 2. 값과 주소

연산의 피연산자는 다음 다섯 종류다.

```text
Operand ::= temp(%vN)
          | argument(name)
          | integer(n)
          | text(s)
          | sizeof(type)
```

임시값은 함수의 지역 SSA형 계산 결과다. C 지역 변수는 값 자체가 아니라 `alloc stack`으로 만든 주소를 갖고, 읽기와 쓰기는 `load`와 `store`로 명시한다.

## 3. 연산

| 연산 | 의미 |
| --- | --- |
| `alloc stack n` | 현재 프레임에 `n`바이트 객체 주소 생성 |
| `alloc heap n` | 새 힙 객체 주소 생성 |
| `load T from p` | 주소 `p`에서 `sizeof(T)`바이트 읽기 |
| `store T v to p` | 주소 `p`에 `sizeof(T)`바이트 쓰기 |
| `address_field p + k` | 구조체 시작 주소에서 필드 byte offset `k` 계산 |
| `address_index p[i] scale n` | `p + i*n` 주소 계산 |
| `unary`, `binary` | 타입이 기록된 스칼라 계산 |
| `phi` | 여러 선행 block에서 들어온 값 중 실제 경로의 값을 선택 |
| `input` | 입력 스트림에서 값을 받아 목적지 주소에 기록하고 성공 개수 반환 |
| `call` | 내부 함수 또는 명세된 외부 함수 호출 |
| `free` | 힙 객체의 수명 종료 |
| `branch c ? b1 : b2` | `c`의 truth value에 따라 다음 블록 결정 |
| `jump b` | 무조건 다음 블록으로 이동 |
| `return v` | 현재 프레임 종료 및 호출자에게 반환 |
| `unreachable` | 정의된 실행이 도달해서는 안 되는 함수 끝 |

`address_field`와 `address_index`는 주소만 계산하며 메모리를 읽거나 쓰지 않는다. 실제 OOB/UAF 판정은 이후 `load`, `store`, `free`, 외부 함수가 주소를 사용할 때 수행한다.

`load`와 `store`는 `[offset, offset + width)` 전체가 객체의 `[0, size)`에 포함되는지 검사한다. 객체가 이미 종료되었으면 `UseAfterFree`, 범위를 벗어나면 `OOB`, 아직 기록되지 않은 바이트를 읽으면 `UninitializedRead`가 된다. `free`는 살아 있는 힙 객체의 offset 0만 허용하며 동일 객체를 다시 종료하면 `DoubleFree`가 된다.

## 4. 재귀적 하위 변환

`L_e(e)`는 식을 계산하는 Core 연산열과 결과 operand를, `L_s(s)`는 문장을 CFG 조각으로 변환한 결과를 뜻한다.

```text
L_e(n)       = ([], integer(n))
L_e(x)       = ([p = address-of-local x; v = load p], v)
L_e(&e)      = L_lvalue(e)
L_e(*p)      = L_e(p) ++ [v = load p]
L_e(a[i])    = L_e(a) ++ L_e(i) ++ [q = address_index a i scale sizeof(T); v = load q]
L_e(p + i)   = L_e(p) ++ L_e(i) ++ [q = address_index p i scale sizeof(*p)]
L_e(i + p)   = L_e(i) ++ L_e(p) ++ [q = address_index p i scale sizeof(*p)]
L_e(p - i)   = L_e(p) ++ L_e(i) ++ [j = unary - i; q = address_index p j scale sizeof(*p)]
L_e(p->f)    = L_e(p) ++ [q = address_field p offset(f); v = load q]
L_e(l = r)   = L_lvalue(l) ++ L_e(r) ++ [store r to l]
L_e(f(args)) = map(L_e, args) ++ [v = call f(args)]
```

지역 선언은 값의 종류와 관계없이 주소를 먼저 만든다.

```text
L_s(T x;)     = [p = alloc stack sizeof(T)]
L_s(T x = e;) = [p = alloc stack sizeof(T)] ++ L_e(e) ++ [store e to p]
L_s(return e)  = L_e(e) ++ [return e]
```

조건문과 반복문은 명시적인 블록으로 변환한다.

```text
L_s(if c then s1 else s2):
    current: L_e(c); branch c ? then : else
    then:    L_s(s1); jump merge
    else:    L_s(s2); jump merge
    merge:   ...

L_s(while c do s):
    current: jump condition
    condition: L_e(c); branch c ? body : exit
    body:      L_s(s); jump condition
    exit:      ...
```

`for(init; condition; step) body`는 `init → condition → body → step → condition` 블록으로 낮춘다. `&&`와 `||`도 오른쪽 식을 필요한 경우에만 계산하도록 `logic.rhs`, `logic.short`, `logic.merge` 블록으로 변환하고, merge block의 `phi`가 0/1 결과를 선택한다.

## 5. 호출과 입출력

- 내부 함수와 일반 외부 함수는 `call`로 표현한다.
- `malloc(n)`은 `alloc heap n`으로 낮춘다.
- `free(p)`는 `free p`로 낮춘다.
- 지원되는 `scanf` 한 항목은 `input stdin`으로 낮춘다.
- `memset`, `memcpy`, `strcpy`는 명세된 바이트 버퍼 효과를 갖는 외부 `call`이다.
- `write(fd, src, count)`는 음수 descriptor에서 -1을 반환하고, 그 외에는 `src`의 `count`바이트 span을 읽기 범위 검사한 뒤 `count`를 반환하는 외부 `call`이다.
- `strlen(src)`는 NUL을 만날 때까지 1바이트 `read` 의미를 반복하며, `getpid()`는 결정적인 환경값 1을 반환하는 외부 `call`이다.

## 6. 검증 조건

검증기는 다음을 fail-closed 방식으로 확인한다.

1. `main`과 각 함수의 entry block이 존재한다.
2. 함수와 block, operation, temporary ID가 중복되지 않는다.
3. 모든 block의 마지막 연산이 하나의 terminator다.
4. terminator 뒤에 다른 연산이 없다.
5. `branch`와 `jump`의 목적지가 같은 함수의 block이다.
6. 각 연산의 필수 operand와 source metadata가 존재한다.
7. 지원하지 않는 연산이나 operand 종류가 없다.

현재 정적 검증은 임시값의 dominance까지 증명하지 않는다. 실행기는 실제 경로에서 정의되지 않은 temporary, 잘못된 `phi`, 지원하지 않는 외부 함수 의미를 fail-closed 방식으로 거부한다.

## 7. 현재 경계

- 대상 layout은 little-endian x86-64, 64비트 pointer로 고정한다.
- 전역 객체 목록은 형식에 존재하지만 C 프런트엔드가 아직 생성하지 않는다.
- 포인터 offset은 `address_field`와 `address_index`로 계산하며 Core 실행기가 바이트 범위를 검사한다. 타입이 알려진 `p+i`, `i+p`, `p-i`, `*(p+i)`는 원소 크기를 명시적인 `scale`로 보존한다.
- 포인터 사이의 뺄셈·순서 비교, 포인터 cast·재해석, 구조체 포인터 산술, 간접 호출, `switch`, `break`, `continue`, 여러 입력 스트림은 아직 프런트엔드 범위 밖이다.
- 공개판은 DSL에서 생성한 Sky-Garden 상태 전이 퍼즐 하나로 통일하고, Core CFG와 operation ledger는 차등 검증을 위한 비공개 산출물로 유지한다.

현재 차등 시험 범위에서는 기존 DSL과 Core 바이트 실행기가 같은 입력에서 동일한 최초 오류 Move와 오류 종류를 반환한다. 임의 C/ELF 전체에 대한 의미 보존 증명은 아니며, 향후 ELF 프런트엔드는 이 형식을 직접 생성하도록 확장한다.
