# Juliet external benchmark selection protocol

This protocol was fixed before converter or model outcomes were collected.

## Population and source

- NIST SARD Juliet C/C++ 1.3 accepted test cases
- Language: C
- Weaknesses: CWE-121 and CWE-122
- State: mixed, so each upstream case contains a labeled bad and good path
- Flow variants: 01 (baseline) and 02 (constant control-flow variant)
- Sink families supported by the current converter: element-wise loop, `memcpy` on byte buffers, and `strcpy`

NIST's labels, not converter or model output, define the expected result. Each mixed case is split into one bad and one good program, yielding 24 evaluation programs.

## Fixed strata

| SARD IDs | CWE | Storage | Sink | Flow variants |
| --- | --- | --- | --- | --- |
| 63072, 63073 | 121 | stack | loop | 01, 02 |
| 63112, 63113 | 121 | stack | byte `memcpy` | 01, 02 |
| 65800, 65801 | 121 | stack | loop | 01, 02 |
| 67112, 67113 | 121 | stack | `strcpy` | 01, 02 |
| 233044, 233045 | 122 | heap | loop | 01, 02 |
| 233883, 233884 | 122 | heap | `strcpy` | 01, 02 |

The first four strata cover stack overflows with off-by-one and oversized-copy sources. The final two cover heap under-allocation. Variant 02 adds a source-level branch without changing the NIST label.

## Mechanical adaptation policy

The adapter may only:

1. select the upstream bad or good function according to NIST's `OMITBAD`/`OMITGOOD` split;
2. inline the selected same-file helper needed by that function;
3. replace Juliet output helpers with side-effect-free stubs;
4. replace an allocation-failure `exit` with return from the isolated scenario;
5. materialize constant `ALLOCA` storage as an equivalent function-lifetime local array;
6. expand a zero aggregate initializer into explicit zero stores when needed by the supported AST subset;
7. add one inert integer `scanf` token so every public puzzle has the same answer interface.

It may not change an allocation size, copy bound, loop bound, branch condition, array extent, pointer offset, or string literal. Adaptation is rejected if the generated bad and good programs do not reproduce the corresponding NIST label under AddressSanitizer.

## Evaluation

- Converter support is checked before puzzle generation.
- Puzzle DSL and Puzzle Core IR must agree.
- Bad programs must produce an invalid transition; good programs must return normally.
- Native adapted C is compiled with AddressSanitizer and must agree with the NIST label.
- Public puzzles are evaluated in isolated model threads without source, private ledger, label, or paired-program identity.
- Primary metrics: bad recall, good specificity, balanced accuracy, and exact first-Phase agreement.

This is a deterministic stratified pilot, not a random sample of all 64,099 Juliet cases. Results therefore measure the supported subset only.
